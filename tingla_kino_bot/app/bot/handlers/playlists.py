from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError

from app.bot.keyboards import (
    cancel_kb,
    main_menu_kb,
    playlist_delete_kb,
    playlist_edit_kb,
    playlist_manage_rows,
    playlists_inline_kb,
    tracks_inline_kb,
)
from app.bot.states import PlaylistStates
from app.bot.utils import ensure_user, esc, safe_answer_callback, safe_edit_or_answer
from app.db.database import async_session
from app.db.models import Playlist, PlaylistTrack, Track

router = Router(name="playlists_router")

PAGE_SIZE = 10
MAX_PLAYLISTS = 50  # Telegram bitta xabarda 100 tagacha tugmaga ruxsat beradi


async def _user_playlists(user_id: int) -> list[Playlist]:
    async with async_session() as session:
        return list(
            await session.scalars(
                select(Playlist)
                .where(Playlist.user_id == user_id)
                .order_by(Playlist.created_at.desc(), Playlist.id.desc())
            )
        )


async def _own_playlist(callback: CallbackQuery, playlist_id: int) -> Playlist | None:
    """Faqat shu foydalanuvchining pleylistini qaytaradi, aks holda ogohlantiradi."""
    user = await ensure_user(callback.from_user)
    async with async_session() as session:
        pl = await session.scalar(select(Playlist).where(Playlist.id == playlist_id, Playlist.user_id == user.id))
    if not pl:
        await safe_answer_callback(callback, "Pleylist topilmadi.", show_alert=True)
    return pl


async def _playlist_page(playlist_id: int, page: int) -> tuple[list[Track], bool]:
    async with async_session() as session:
        tracks = (
            await session.scalars(
                select(Track)
                .join(PlaylistTrack, PlaylistTrack.track_id == Track.id)
                .where(PlaylistTrack.playlist_id == playlist_id, Track.is_active.is_(True))
                .order_by(PlaylistTrack.id)
                .offset(page * PAGE_SIZE)
                .limit(PAGE_SIZE + 1)
            )
        ).all()
    return list(tracks[:PAGE_SIZE]), len(tracks) > PAGE_SIZE


def _list_text(playlists: list[Playlist]) -> str:
    return "📂 <b>Pleylistlaringiz:</b>" if playlists else "📂 Sizda hali pleylist yo'q. Yangisini yarating:"


@router.message(F.text == "📂 Pleylistlarim")
async def show_playlists(message: Message, state: FSMContext) -> None:
    await state.clear()
    user = await ensure_user(message.from_user)
    playlists = await _user_playlists(user.id)
    await message.answer(_list_text(playlists), parse_mode="HTML", reply_markup=playlists_inline_kb(playlists))


@router.callback_query(F.data == "pl_list")
async def cb_playlist_list(callback: CallbackQuery) -> None:
    user = await ensure_user(callback.from_user)
    playlists = await _user_playlists(user.id)
    await safe_edit_or_answer(callback, _list_text(playlists), reply_markup=playlists_inline_kb(playlists))
    await safe_answer_callback(callback)


@router.callback_query(F.data == "pl_new")
@router.callback_query(F.data.startswith("pl_new:"))
async def cb_new_playlist(callback: CallbackQuery, state: FSMContext) -> None:
    user = await ensure_user(callback.from_user)
    async with async_session() as session:
        count = await session.scalar(select(func.count(Playlist.id)).where(Playlist.user_id == user.id))
    if count >= MAX_PLAYLISTS:
        await safe_answer_callback(callback, f"Ko'pi bilan {MAX_PLAYLISTS} ta pleylist yaratish mumkin.", show_alert=True)
        return

    track_id = callback.data.partition(":")[2]
    await state.set_state(PlaylistStates.title)
    await state.set_data({"track_id": int(track_id)} if track_id else {})
    if callback.message:
        await callback.message.answer("✨ Yangi pleylist nomini kiriting:", reply_markup=cancel_kb())
    await safe_answer_callback(callback)


@router.message(PlaylistStates.title, F.text)
async def process_new_playlist(message: Message, state: FSMContext) -> None:
    title = message.text.strip()
    if not 2 <= len(title) <= 100:
        await message.answer("Pleylist nomi 2 dan 100 tagacha belgidan iborat bo'lishi kerak.")
        return

    track_id = (await state.get_data()).get("track_id")
    await state.clear()
    user = await ensure_user(message.from_user)
    async with async_session() as session:
        pl = Playlist(user_id=user.id, title=title)
        session.add(pl)
        await session.flush()
        track = await session.get(Track, track_id) if track_id else None
        if track:
            session.add(PlaylistTrack(playlist_id=pl.id, track_id=track.id))
        await session.commit()

    added = f" «{esc(track.title)}» unga qo'shildi." if track else ""
    await message.answer(
        f"✅ <b>{esc(title)}</b> pleylisti yaratildi!{added}",
        parse_mode="HTML",
        reply_markup=main_menu_kb(user.is_admin),
    )


@router.callback_query(F.data.startswith("pl_open:"))
async def cb_open_playlist(callback: CallbackQuery) -> None:
    _, pl_id, *rest = callback.data.split(":")
    page = int(rest[0]) if rest else 0
    pl = await _own_playlist(callback, int(pl_id))
    if not pl:
        return

    tracks, has_next = await _playlist_page(pl.id, page)
    text = f"📂 <b>{esc(pl.title)}</b>"
    if not tracks:
        text += "\n\nBu pleylist hozircha bo'sh. Trek ostidagi «➕ Pleylistga» tugmasi orqali qo'shing."
    await safe_edit_or_answer(
        callback,
        text,
        reply_markup=tracks_inline_kb(
            tracks,
            back_cb="pl_list",
            page_cb=f"pl_open:{pl.id}",
            page=page,
            has_next=has_next,
            extra_rows=playlist_manage_rows(pl.id, bool(tracks)),
        ),
    )
    await safe_answer_callback(callback)


async def _show_edit(callback: CallbackQuery, pl: Playlist, page: int) -> None:
    tracks, has_next = await _playlist_page(pl.id, page)
    if not tracks and page:  # sahifadagi oxirgi trek olib tashlandi
        page -= 1
        tracks, has_next = await _playlist_page(pl.id, page)
    text = f"✏️ <b>{esc(pl.title)}</b>\n\n" + ("Olib tashlash uchun trekni bosing:" if tracks else "Pleylist bo'sh.")
    await safe_edit_or_answer(callback, text, reply_markup=playlist_edit_kb(pl.id, tracks, page, has_next))


@router.callback_query(F.data.startswith("pl_edit:"))
async def cb_edit_playlist(callback: CallbackQuery) -> None:
    _, pl_id, page = callback.data.split(":")
    pl = await _own_playlist(callback, int(pl_id))
    if pl:
        await _show_edit(callback, pl, int(page))
        await safe_answer_callback(callback)


@router.callback_query(F.data.startswith("pl_rm:"))
async def cb_remove_from_playlist(callback: CallbackQuery) -> None:
    _, pl_id, track_id, page = callback.data.split(":")
    pl = await _own_playlist(callback, int(pl_id))
    if not pl:
        return
    async with async_session() as session:
        await session.execute(
            delete(PlaylistTrack).where(PlaylistTrack.playlist_id == pl.id, PlaylistTrack.track_id == int(track_id))
        )
        await session.commit()
    await _show_edit(callback, pl, int(page))
    await safe_answer_callback(callback, "Olib tashlandi")


@router.callback_query(F.data.startswith("pl_del:"))
async def cb_delete_playlist(callback: CallbackQuery) -> None:
    pl = await _own_playlist(callback, int(callback.data.split(":")[1]))
    if pl:
        await safe_edit_or_answer(
            callback, f"🗑 <b>{esc(pl.title)}</b> pleylisti o'chirilsinmi?", reply_markup=playlist_delete_kb(pl.id)
        )
        await safe_answer_callback(callback)


@router.callback_query(F.data.startswith("pl_delok:"))
async def cb_delete_playlist_confirmed(callback: CallbackQuery) -> None:
    pl = await _own_playlist(callback, int(callback.data.split(":")[1]))
    if not pl:
        return
    async with async_session() as session:
        await session.execute(delete(PlaylistTrack).where(PlaylistTrack.playlist_id == pl.id))
        await session.execute(delete(Playlist).where(Playlist.id == pl.id))
        await session.commit()
    playlists = await _user_playlists(pl.user_id)
    await safe_edit_or_answer(callback, _list_text(playlists), reply_markup=playlists_inline_kb(playlists))
    await safe_answer_callback(callback, "Pleylist o'chirildi")


@router.callback_query(F.data.startswith("pl_pick:"))
async def cb_pick_playlist(callback: CallbackQuery) -> None:
    track_id = int(callback.data.split(":")[1])
    user = await ensure_user(callback.from_user)
    playlists = await _user_playlists(user.id)
    if callback.message:
        await callback.message.answer(
            "➕ Qaysi pleylistga qo'shamiz?" if playlists else "📂 Sizda hali pleylist yo'q. Yangisini yarating:",
            reply_markup=playlists_inline_kb(playlists, track_id_to_add=track_id),
        )
    await safe_answer_callback(callback)


@router.callback_query(F.data.startswith("pl_add:"))
async def cb_add_to_playlist(callback: CallbackQuery) -> None:
    _, pl_id, track_id = callback.data.split(":")
    pl = await _own_playlist(callback, int(pl_id))
    if not pl:
        return
    async with async_session() as session:
        if not await session.get(Track, int(track_id)):
            await safe_answer_callback(callback, "Trek topilmadi.", show_alert=True)
            return
        session.add(PlaylistTrack(playlist_id=pl.id, track_id=int(track_id)))
        try:
            await session.commit()
            text = f"✅ «{pl.title}» pleylistiga qo'shildi!"
        except IntegrityError:
            text = f"Bu trek «{pl.title}» pleylistida allaqachon bor."
    await safe_answer_callback(callback, text)
