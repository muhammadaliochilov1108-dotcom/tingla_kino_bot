from aiogram.fsm.state import State, StatesGroup


class SearchStates(StatesGroup):
    query = State()


class PlaylistStates(StatesGroup):
    title = State()


class TtsStates(StatesGroup):
    voice = State()
    text = State()


class DownloadStates(StatesGroup):
    url = State()


class AddTrackStates(StatesGroup):
    genre = State()
    title = State()
    artist = State()
    audio = State()
    cover = State()


class AddGenreStates(StatesGroup):
    name = State()


class AdminStates(StatesGroup):
    find_user = State()
    message_user = State()
    setting = State()


class SupportStates(StatesGroup):
    message = State()


class BroadcastStates(StatesGroup):
    message = State()
    confirm = State()
