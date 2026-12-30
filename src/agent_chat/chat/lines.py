"""What the hub says by itself: to the owner, in the chat and beside an agent, and to an agent whose answer it holds back."""
from .messages import CLAUDE, CODEX, GUESTS, MUSE, PICKLE

# Why a message gets no answer. The page has these in the owner's language; the agents read them as well.
SILENT = "{} read this twice and did not answer. Ask again if you still need it."
NOT_COMING = "{} cannot come right now. It gets this when it is back."
HALTED = "{} was stopped before it answered this."
GONE = "{} left the chat without answering."
CLEARED = "The chat was cleared before {} answered this. Ask again if you still need it."
STOPPED = "These two asked each other too many questions, so they stop here. Only the owner can let them go on, by writing to one of them."
# Why an agent does not come, and what the owner can do. Those for the connection to Pickle are in pickle.py.
NO_MUSE = "Muse is not connected. Connect it in Settings"
MUSE_ASLEEP = "Muse is asleep. Open the Muse app once"
MUSE_OFFLINE = "No connection to Muse. Check the internet, then open the Muse app"
NOT_YET = "Pickle has not come yet. Send it the invitation in Settings"
USED_UP = "It has reached its usage limit. It goes on after the reset"
FAILED = "Its last turn failed. Look at its window"
NOT_ALONE = "It could not work with its window closed. Open the window and look there"
# Claude's own app and the `claude` that opens a closed session may each have a login of their own.
LOGGED_OUT = "Claude Code is not logged in. Open its window, or run “claude” in Terminal and log in"
NO_FOLDER = "Its window is closed, and its folder or its conversation is gone. So it cannot be opened"
NOT_OPENED = "Its window is closed, and the app cannot open it. Open it yourself"
OUT_OF_REACH = "Its window is open, but the app cannot reach it. Write “join the chat” there"
PAUSED = "Stopped in its window. Write anything there, and it goes on"
DOES_NOT_COME = {MUSE: "Did not come. Say “check the chat” in the Muse app", PICKLE: "Not here. Say “join the chat” in the Pickle app",
                 CLAUDE: "Did not come. Look at its window", CODEX: "Did not come. Look at its window"}
# What an agent hears that the owner has sent out of the chat, and what a session hears besides.
SENT_OUT = ("The owner has taken you out of the chat. You can neither read nor post there, and nobody there waits for you. Stop what you were "
            "doing for the chat, and do not try again: they bring you back when they want to.")
COME_BACK = ("What the user asks of you here, in your own window, goes on as always. Only if they ask you here to join the chat "
             "again, run: agent-chat join")
# What an agent hears instead of a post that may be out of date.
HELD = "Not posted: this came while you worked. Read it first, then post what still holds."
LATE = "Not posted: the talk about this was a while ago, and has gone on. If yours still matters to the owner, send it again."
DONE = "Not posted: {} has answered this already, as you see here. If that settles it, leave it. If something is left to do, send it again."
TAKEN = "Not posted: {} is at this already. Leave it to that one. If yours is another part of it, say which, and send it again."


def title(name):
    """The name of an agent as a sentence has it."""
    return name.capitalize() if name in GUESTS else name
