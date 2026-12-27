"""What the Mac and the phone say to each other, encrypted. Sealed.kt does the same on the phone."""
import json
import struct

# The first byte of what goes over the line: who begins, who answers that, and what is sealed.
HELLO, READY, DATA = 1, 2, 3


class Sealed:
    """One conversation over the line. Each side brings 16 random bytes, so its keys are new each time and nothing of an earlier
    one can be sent again. Every message counts on, so none can be left out, doubled or put elsewhere."""

    def __init__(self, secret, phone_salt, mac_salt, is_mac=True):
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        from cryptography.hazmat.primitives.hashes import SHA256
        from cryptography.hazmat.primitives.kdf.hkdf import HKDF

        def cipher(side):
            return AESGCM(HKDF(SHA256(), 32, phone_salt + mac_salt, b"agent-chat " + side).derive(secret))
        mine, theirs = (b"mac", b"phone") if is_mac else (b"phone", b"mac")
        self.out, self.into, self.sent, self.got = cipher(mine), cipher(theirs), 0, 0

    def seal(self, head, body=b""):
        plain = json.dumps(head).encode()
        self.sent += 1
        return bytes([DATA]) + self.out.encrypt(self.sent.to_bytes(12), struct.pack(">I", len(plain)) + plain + body, None)

    def open(self, message):
        """The head and the body; an error if anybody has touched it."""
        plain = self.into.decrypt((self.got + 1).to_bytes(12), message[1:], None)
        self.got += 1
        [size] = struct.unpack(">I", plain[:4])
        return json.loads(plain[4:4 + size]), plain[4 + size:]
