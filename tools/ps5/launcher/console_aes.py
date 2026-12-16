"""The AES modes used by OpenSmash's archive reader, backed by the port's libavutil."""
import _opensmash_io


class AES:
    MODE_ECB = 1
    MODE_CTR = 6

    @classmethod
    def new(cls, key, mode, *, nonce=b"", initial_value=0):
        if mode not in (cls.MODE_ECB, cls.MODE_CTR) or nonce:
            raise ValueError("Unsupported archive cipher mode")
        return cls(key, initial_value if mode == cls.MODE_CTR else None)

    def __init__(self, key, counter):
        self.key = key
        self.counter = counter
        self.position = 0

    def encrypt(self, data):
        return self._crypt(data, False)

    def decrypt(self, data):
        return self._crypt(data, True)

    def _crypt(self, data, decrypt):
        if self.counter is None:
            return _opensmash_io.aes128(self.key, data, decrypt, None)
        block, skip = divmod(self.position, 16)
        iv = ((self.counter + block) % (1 << 128)).to_bytes(16, "big")
        result = _opensmash_io.aes128(self.key, bytes(skip) + data if skip else data, False, iv)
        self.position += len(data)
        return result[skip:] if skip else result
