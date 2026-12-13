import base64
import io
import math
import struct
import wave
import zlib

import numpy as np

SAMPLE_RATE = 16000
FFT_SIZE = 2048
HOP_SIZE = 128
MAX_PEAKS = 255

# Shazam chastota diapazonlari (Hz -> bin indeks: bin = freq * 2048 / 16000)
# 250..520, 520..1450, 1450..3500, 3500..5500
BANDS = [
    (0x00, 250, 520),
    (0x01, 520, 1450),
    (0x02, 1450, 3500),
    (0x03, 3500, 5500),
]


def read_wav_mono_16k(wav_path: str) -> np.ndarray:
    with wave.open(wav_path, "rb") as wf:
        channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        rate = wf.getframerate()
        raw = wf.readframes(wf.getnframes())

    if sampwidth != 2:
        raise ValueError("WAV fayl 16-bit PCM bo'lishi kerak")

    samples = np.frombuffer(raw, dtype=np.int16)
    if channels > 1:
        samples = samples.reshape(-1, channels).mean(axis=1).astype(np.int16)
    if rate != SAMPLE_RATE and len(samples) > 0:
        new_len = int(len(samples) * SAMPLE_RATE / rate)
        indices = np.linspace(0, len(samples) - 1, new_len)
        samples = np.interp(indices, np.arange(len(samples)), samples).astype(np.int16)
    return samples


def build_shazam_signature(samples: np.ndarray) -> tuple[str, int]:
    """16 kHz mono int16 namunalardan Shazam base64 imzosini va millisekund davomiyligini yaratadi."""
    max_samples = min(len(samples), SAMPLE_RATE * 12)
    samples = samples[:max_samples]
    sample_ms = int(len(samples) * 1000 / SAMPLE_RATE)
    if len(samples) < FFT_SIZE:
        raise ValueError("Audio parcha juda qisqa")

    window = np.hanning(FFT_SIZE).astype(np.float64)
    # 1025 ta chastota binlari, har bir qadam 128 namuna (8 ms)
    num_frames = (len(samples) - FFT_SIZE) // HOP_SIZE + 1
    band_peaks: dict[int, list[tuple[int, int, int]]] = {b[0]: [] for b in BANDS}

    ring_mags: list[np.ndarray] = []
    for frame_idx in range(num_frames):
        start = frame_idx * HOP_SIZE
        chunk = samples[start : start + FFT_SIZE].astype(np.float64) * window
        spectrum = np.fft.rfft(chunk)
        # Shazam log-magnituda shkalasi
        mag = (np.abs(spectrum) ** 2) / (1 << 17)
        mag = np.where(mag < 1e-10, 1e-10, mag)
        ring_mags.append(mag)

    if len(ring_mags) < 6:
        raise ValueError("Audio parcha tahlil uchun yetarli emas")

    mags = np.stack(ring_mags, axis=0)  # (T, 1025)
    # Lokal maksimumlarni tekshirish (vaqt bo'yicha ±2, chastota bo'yicha ±2)
    for t in range(2, len(mags) - 2):
        row = mags[t]
        for band_id, f_low, f_high in BANDS:
            b_low = max(2, int(f_low * FFT_SIZE / SAMPLE_RATE))
            b_high = min(1022, int(f_high * FFT_SIZE / SAMPLE_RATE))
            if b_high <= b_low:
                continue

            sub = row[b_low:b_high]
            local_idx = int(np.argmax(sub))
            b = b_low + local_idx
            peak_val = float(row[b])
            if peak_val < 1.0 / 64.0:
                continue

            # 5x5 qo'shnilardan katta bo'lishi kerak
            patch = mags[t - 2 : t + 3, b - 2 : b + 3]
            if peak_val >= float(np.max(patch)):
                mag_int = min(65535, int(math.log(max(1.0 / 64.0, peak_val)) * 1477.3 + 6144))
                freq_bin = int(b * 64)
                band_peaks[band_id].append((t, mag_int, freq_bin))

    # Har bir band uchun Shazam binary blokini yig'ish
    body = io.BytesIO()
    for band_id, _, _ in BANDS:
        peaks = band_peaks[band_id][:MAX_PEAKS]
        if not peaks:
            continue
        band_buf = io.BytesIO()
        prev_t = 0
        for t, mag_int, freq_bin in peaks:
            dt = t - prev_t
            while dt >= 255:
                band_buf.write(struct.pack("<B", 255))
                band_buf.write(struct.pack("<I", t))
                dt = 0
            band_buf.write(struct.pack("<BHH", dt, mag_int & 0xFFFF, freq_bin & 0xFFFF))
            prev_t = t

        band_bytes = band_buf.getvalue()
        while len(band_bytes) % 4 != 0:
            band_bytes += b"\x00"
        body.write(struct.pack("<II", 0x60030040 + band_id, len(band_bytes)))
        body.write(band_bytes)

    body_bytes = body.getvalue()
    # Header (48 bayt)
    # 0xCAFE2580, crc32, total_size, unk1, unk2, 0x94119C00 (16kHz), unk3, unk4, sample_count, 0x007C0000, 0x40000000, size_body
    total_size = 48 + len(body_bytes)
    header_without_crc = struct.pack(
        "<10I",
        total_size,
        0,
        0,
        (3 << 27),
        0,
        0,
        int(len(samples) + SAMPLE_RATE * 0.24),
        0x007C0000,
        0x40000000,
        len(body_bytes),
    )
    # 48-baytli to'liq sarlavha
    raw_after_crc = struct.pack("<I", total_size) + struct.pack(
        "<10I",
        0,
        0,
        (3 << 27),
        0,
        0,
        int(len(samples) + SAMPLE_RATE * 0.24),
        0x007C0000,
        0x40000000,
        len(body_bytes),
        0,
    )[:40]
    payload_for_crc = raw_after_crc + body_bytes
    crc = zlib.crc32(payload_for_crc) & 0xFFFFFFFF

    full_sig = struct.pack("<II", 0xCAFE2580, crc) + payload_for_crc
    encoded = base64.b64encode(full_sig).decode("ascii")
    return f"data:audio/vnd.shazam.sig;base64,{encoded}", sample_ms
