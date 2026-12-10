from aiogram.fsm.state import State, StatesGroup


class DraftStates(StatesGroup):
    choosing_channel = State()
    title = State()
    post_text = State()
    terms_text = State()
    partner_channels = State()
    partner_link = State()
    image = State()
    winners_count = State()
    deadline = State()


class EditStates(StatesGroup):
    title = State()
    text = State()
    terms = State()
    deadline = State()
    winners = State()
    image = State()


class CaptchaStates(StatesGroup):
    answer = State()
