"""
april/privacy/crypto.py
-------------------------
เข้ารหัสทีละช่องข้อมูล: "enc1:" + base64url(nonce 12 ไบต์ + ciphertext + tag) ด้วย AES-256-GCM
ข้อความที่ไม่มี prefix = ข้อความธรรมดา (ข้อมูลเก่าก่อนเปิดเข้ารหัส) — อ่านได้ตามเดิม และถูกเข้ารหัสตอน migrate
"""

import base64
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

PREFIX = "enc1:"
LOCKED = "[ข้อมูลเข้ารหัส — ไม่มีกุญแจที่ถูกต้อง]"


class Cipher:
    def __init__(self, key: bytes):
        self._aes = AESGCM(key)

    def encrypt(self, text: str) -> str:
        nonce = os.urandom(12)
        return PREFIX + base64.urlsafe_b64encode(nonce + self._aes.encrypt(nonce, text.encode(), None)).decode()

    def decrypt(self, value: str) -> str:
        if not is_encrypted(value):
            return value
        raw = base64.urlsafe_b64decode(value[len(PREFIX):])
        try:
            return self._aes.decrypt(raw[:12], raw[12:], None).decode()
        except InvalidTag:
            return LOCKED


def is_encrypted(value) -> bool:
    return isinstance(value, str) and value.startswith(PREFIX)
