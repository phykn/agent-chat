import os

from ..chat import pictures


class Pictures:
    """The pictures in the messages."""

    def pictures_for(self, ids):
        """The messages that answer one of these with a picture, oldest first."""
        rows = self.db.execute(f"select * from messages where reply_to in ({', '.join('?' * len(ids))}) and id in (select id from pictures) "
                               "order by id", ids)
        return [self.read(r) for r in rows]

    def add_pictures(self, id, text, sizes={}):
        for n, path in enumerate(pictures.find(text)):
            place = pictures.place(path)
            width, height = sizes.get(path) or (None if place else pictures.size(path)) or (None, None)
            self.db.execute("insert or ignore into pictures(id, n, path, place, width, height) values (?, ?, ?, ?, ?, ?)",
                            (id, n, os.path.expanduser(path), place, width, height))

    def pictures(self, first, last):
        """The pictures of the messages from one id to another, by message; without those that are known not to be there."""
        found = {}
        for r in self.db.execute("select * from pictures where id between ? and ? and copy is not '' order by id, n", (first, last)):
            found.setdefault(r["id"], []).append({key: r[key] for key in ("n", "path", "copy", "small", "width", "height")})
        return found

    def picture(self, id, n):
        row = self.db.execute("select * from pictures where id = ? and n = ?", (id, n)).fetchone()
        return dict(row) if row else None

    def all_pictures(self, limit, before=None):
        """The pictures of the whole chat, the latest first, up to about this many; each message with all of its own."""
        rows = self.db.execute("select messages.*, n, path, copy, small, width, height from pictures join messages using (id) "
                               "where copy is not '' and id < ? order by id desc, n", (before or 2 ** 62,))
        found = []
        for row in rows:
            if len(found) >= limit and found[-1]["id"] != row["id"]:
                break
            found.append(self.read(row))
        return found

    def missing_pictures(self, place):
        """Those in this place that nobody has copied yet, the latest first."""
        return [dict(r) for r in self.db.execute(
            "select id, n, path from pictures where copy is null and place = ? order by id desc, n", (place,))]

    def set_picture(self, id, n, found):
        """Notes the copy of a picture, or that it is not there."""
        found = found or {"copy": "", "small": None, "width": None, "height": None}
        self.db.execute("update pictures set copy = :copy, small = :small, width = :width, height = :height "
                        "where id = :id and n = :n", {**found, "id": id, "n": n})

    def copies(self):
        """The files of all copies, the latest first."""
        return [name for r in self.db.execute("select copy, small from pictures where copy > '' order by id desc, n") for name in r]
