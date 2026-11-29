"""
april/privacy
---------------
ข้อมูลส่วนบุคคลของเจ้านายอยู่บนเครื่องเท่านั้น (เปิดเป็นค่าเริ่มต้นใน AprilAPI · April เปิดเองได้)
  keys.py     กุญแจ 256 บิตใน Keychain ของ Mac (ไม่เขียนลงดิสก์ ไม่ผ่าน argv)
  crypto.py   เข้ารหัสทีละช่องข้อมูลด้วย AES-256-GCM (memory/store.py ใช้)       APRIL_ENCRYPT_DATA
  redact.py   ปิดบังเลขบัตร เบอร์โทร อีเมล บัญชี บัตรเครดิต + โปรไฟล์ที่ตั้งเป็น "ปิดบัง"
              ก่อนส่งให้โมเดล cloud แล้วแปลงกลับบนเครื่อง (llm/router.py ใช้)       APRIL_REDACT_CLOUD
"""
