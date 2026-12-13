from sqlalchemy import select

from app.db.database import async_session, init_db
from app.db.models import Genre, Track


async def seed_database() -> None:
    await init_db()
    async with async_session() as session:
        existing = await session.scalar(select(Genre.id).limit(1))
        if existing is not None:
            return

        g_uzpop = Genre(name="O'zbek Pop & Indie", slug="uzbek-pop")
        g_lofi = Genre(name="Lo-Fi & Chill", slug="lofi-chill")
        g_oriental = Genre(name="Sharqona & Ud", slug="oriental-oud")
        g_synth = Genre(name="Elektron & Synth", slug="electronic-synth")
        session.add_all([g_uzpop, g_lofi, g_oriental, g_synth])
        await session.flush()

        tracks = [
            Track(
                genre_id=g_uzpop.id,
                title="Samarqand Kechasi (Demo)",
                artist="Azizbek & Registon",
                duration_sec=5,
                audio_url="media/samarkand_nights.wav",
                cover_url="",
                plays_count=1420,
            ),
            Track(
                genre_id=g_lofi.id,
                title="Lo-Fi Choyxona (Demo)",
                artist="Miras Beats",
                duration_sec=5,
                audio_url="media/lo_fi_choyxona.wav",
                cover_url="",
                plays_count=980,
            ),
            Track(
                genre_id=g_oriental.id,
                title="Registon Jazz (Demo)",
                artist="Samarqand Quartet",
                duration_sec=5,
                audio_url="media/registon_jazz.wav",
                cover_url="",
                plays_count=865,
            ),
            Track(
                genre_id=g_synth.id,
                title="Toshkent Metro (Demo)",
                artist="Kamilov Synth",
                duration_sec=5,
                audio_url="media/toshkent_metro.wav",
                cover_url="",
                plays_count=1210,
            ),
            Track(
                genre_id=g_oriental.id,
                title="Buxoro Ud (Demo)",
                artist="Usto Karim",
                duration_sec=5,
                audio_url="media/buxoro_oud.wav",
                cover_url="",
                plays_count=740,
            ),
            Track(
                genre_id=g_uzpop.id,
                title="Chorsu Groove (Demo)",
                artist="Lola & Band",
                duration_sec=5,
                audio_url="media/chorsu_groove.wav",
                cover_url="",
                plays_count=1150,
            ),
            Track(
                genre_id=g_lofi.id,
                title="Chimgan Echo (Demo)",
                artist="Nordic Nomad",
                duration_sec=5,
                audio_url="media/chimgan_echo.wav",
                cover_url="",
                plays_count=690,
            ),
            Track(
                genre_id=g_synth.id,
                title="Afsona Synth (Demo)",
                artist="Zafar Wave",
                duration_sec=5,
                audio_url="media/afsona_synth.wav",
                cover_url="",
                plays_count=1030,
            ),
        ]
        session.add_all(tracks)
        await session.commit()


seed_initial_data = seed_database
