class Turn:
    """How it stands with one AI: when it was in the chat, what it was called for, and how its last turn ended. The same for
    all of them."""

    def __init__(self, session=None):
        never = float("-inf")
        # Which session of Claude Code or Codex it is.
        self.session = session
        # When it last read, when it last did anything here, and when its last turn ended, as far as this Mac saw.
        self.read_at = self.at = self.over_at = never
        # When it last got something to do, and when it last posted more than that it is at work.
        self.took_at = self.posted_at = never
        # What it was called for last (a message, and whether that was new or came again), when, and how many calls in a row
        # that makes; and whether the hub has started anew since.
        self.woken, self.resumed = None, False
        # How many calls in a row did not get through, for which message the last one was, and when the next one may go out for it.
        self.refused, self.vain, self.retry_at = 0, None, 0
        # Whether it has answered all that it had: then its turn is as good as over.
        self.done = False
        # Its last post and what came back: sent again after the connection broke, it is not posted twice.
        self.post = None
        # Whether its last answer was held back for something new, and for which messages to everyone one was because another agent does
        # it, or the talk has gone on.
        self.held, self.shown = False, set()
        # Up to where it has been told what the others say, if not as far as it has read.
        self.told_upto = None
        # Where it was in the chat before it last read, what it got to do then, and what told_upto was.
        self.taken = None
        # How many messages came with that which were not for it, and how far back the history shows them.
        self.others = self.back = 0
        # The ids of what it got to answer and has not answered yet, and of what it was told that nobody has.
        self.got, self.lying = [], set()
        # What to take back if it reads after all: see turn_over.
        self.unread_from = None
        # How much it said in its window when its last turn ended.
        self.told = 0
        # Since when only something in its background goes on.
        self.rests_at = None
        # Why its last turn failed, and when its window last asked the owner for a yes.
        self.trouble = self.asked_at = None
        # Whether that was a turn for which the app had opened a closed session, and whether the owner has stopped it.
        self.was_opened = self.is_halted = False
        # Whether Pickle was told that nothing more comes, so that it leaves; and whether it got the rules since it came.
        self.has_left = self.knows_rules = False

    def came(self):
        """Whether it has read since it was called."""
        return not self.woken or self.read_at >= self.woken["at"]
