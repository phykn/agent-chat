import asyncio
import contextlib
import logging
import subprocess
import time

from ...chat import pictures
from ...store import Refused
from ..calling.waiting import LOOK

# How many pictures one session copies at a time, and how many seconds later it looks once more for one that was not there.
BATCH, SECOND_LOOK = 8, 60
# How many bytes the copies of pictures may take on the disk; the oldest go first.
PICTURE_BYTES = 2_000_000_000


class Pictures:
    """The copies of the pictures that the messages name."""

    def wanted(self, place):
        """The pictures in this place that nobody has copied yet. Each is asked for twice at most, in case the file came late."""
        now, wanted = time.monotonic(), []
        for row in self.store.missing_pictures(place):
            times, at = self.looked_for.get((row["id"], row["n"]), (0, 0))
            if times < 2 and (not times or now - at > SECOND_LOOK):
                self.looked_for[row["id"], row["n"]] = times + 1, now
                wanted.append(row)
                if len(wanted) == BATCH:
                    break
        return wanted

    def to_bring(self, folder):
        """The pictures that a session at work in this folder should copy. Where anybody may read, the hub does it itself."""
        place = pictures.place(folder)
        return self.wanted(place) if place else []

    def picture_found(self, id, n, found):
        """Takes what came out about a picture, and shows it in the app."""
        if not found and self.looked_for.get((id, n), (2, 0))[0] < 2:
            return
        self.store.set_picture(id, n, found)
        if self.queues:
            self.broadcast({"pictures": {"id": id, "pictures": self.store.pictures(id, id).get(id, [])}})

    def picture_brought(self, id, n, found=None):
        """A session has copied a picture, or did not find it."""
        if (id, n) not in self.looked_for:
            raise Refused("Nobody asked for this picture.")
        if found:
            found = {key: found[key] for key in ("copy", "small", "width", "height")}
            if not all(pictures.COPY.fullmatch(str(found[key])) and (self.home / "pictures" / found[key]).exists() for key in ("copy", "small")):
                raise Refused("There is no such copy.")
            if not all(type(found[key]) is int and found[key] > 0 for key in ("width", "height")):
                raise Refused("The size is missing.")
        self.picture_found(id, n, found)

    async def copy_picture(self, id, n, path, asked=False):
        """Copies a picture here; asked: because the owner wants to see it, so that the picture stays open if it fails."""
        try:
            found = await asyncio.to_thread(pictures.keep, self.home / "pictures", path)
        except (OSError, subprocess.SubprocessError):
            logging.getLogger("agent_chat").exception("Copying a picture failed")
            found = None
        if found or not asked:
            self.picture_found(id, n, found)
        return found

    async def keep_pictures(self):
        """Copies the pictures that anybody may read. Those on other disks and in the owner's own folders the sessions that
        work there bring, or the owner asks for them: macOS wants a yes before the app looks there."""
        with contextlib.suppress(OSError):
            await asyncio.to_thread(pictures.tidy, self.home / "pictures", self.store.copies(), PICTURE_BYTES)
        while not self.stopping:
            # An old chat has hundreds of them, so one batch follows the other.
            while rows := self.wanted(""):
                for row in rows:
                    await self.copy_picture(**row)
            await self.anything(LOOK * 6)
