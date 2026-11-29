// Edition.swift — รุ่นของแอป: April (โมเดลในเครื่อง + cloud) หรือ AprilAPI (Claude API อย่างเดียว)
//
// โค้ด Swift ชุดเดียว build ได้ 2 แอป (Apple/build.sh --edition api) — ต่างกันแค่ค่าใน Info.plist (AprilEdition)
//   ชื่อ/bundle id · โฟลเดอร์ข้อมูล (~/Library/Application Support/<ชื่อ>) · พอร์ต (8100 / 8101) · ไฟล์อัปเดตบน GitHub
// ติดตั้งคู่กันได้: ข้อมูล ความจำ คีย์ และกุญแจเข้ารหัส (Keychain) แยกกันทั้งหมด
// AprilAPI ไม่ติดตั้ง/เปิด Ollama ไม่มีโมเดลในเครื่อง และเข้ารหัสข้อมูล + ปิดบังข้อมูลส่วนตัวก่อนส่ง Claude เป็นค่าเริ่มต้น

import Foundation

enum Edition {
    static let isAPI = (Bundle.main.object(forInfoDictionaryKey: "AprilEdition") as? String) == "api"
    static let id = isAPI ? "api" : "local"
    static let appName = isAPI ? "AprilAPI" : "April"
    static let port = isAPI ? 8101 : 8100
    /// ไฟล์อัปเดตบน GitHub Releases: April-<รุ่น>.zip / AprilAPI-<รุ่น>.zip
    static func isUpdateAsset(_ name: String) -> Bool { name.hasPrefix("\(appName)-") && name.hasSuffix(".zip") }
    /// ข้อมูลของโปรเจกต์ตอนรันจากโค้ดในเครื่องนักพัฒนา — AprilAPI แยกไว้ data/api ไม่ปนกับ April
    static let devDataSubdir = isAPI ? "data/api" : "data"
}
