// PrivacyTab.swift — แท็บ "ความเป็นส่วนตัว": ข้อมูลส่วนตัวอยู่บนเครื่อง (april/privacy, april/memory/store.py)
//   สถานะ: เข้ารหัสฐานข้อมูล (กุญแจใน Keychain) · ปิดบังข้อมูลก่อนส่ง cloud · ภาพกล้องเบื้องหลัง — เปิด/ปิดได้
//   โปรไฟล์ส่วนตัวแบบมีหมวด: แต่ละช่องเลือกได้ ส่งให้โมเดล / ปิดบัง (cloud เห็นเป็นรหัส) / ในเครื่องเท่านั้น
//   ทดลองปิดบัง: พิมพ์ข้อความแล้วดูว่า cloud จะเห็นอะไร · ส่งออกข้อมูลทั้งหมดเป็น .json · ลบทั้งหมด

import AppKit
import SwiftUI

struct PrivacyTab: View {
    @Bindable var model: SystemModel
    @ViewState private var newCategory = "ครอบครัว"
    @ViewState private var newLabel = ""
    @ViewState private var newValue = ""
    @ViewState private var newShare = ""
    @ViewState private var sample = "โทรหาแม่ 081-234-5678 ส่งบิลไปที่ boss@example.com"
    @ViewState private var confirmWipe = false

    static let levels: [(String, String, String)] = [
        ("share", "ส่งให้โมเดล", "โมเดลเห็นค่าจริง ใช้ตอบได้เต็มที่"),
        ("mask", "ปิดบัง", "cloud เห็นเป็นรหัส แต่เครื่องมือได้ค่าจริง (เช่น ส่งที่อยู่ให้แอปแผนที่)"),
        ("local", "ในเครื่องเท่านั้น", "ไม่ส่งให้โมเดลเลย — ดูได้ที่นี่ที่เดียว"),
    ]

    var body: some View {
        let p = model.privacy
        let items = model.profile.arr("items")
        let categories = (model.profile.obj("categories")).keys.sorted { a, b in
            Self.order.firstIndex(of: a) ?? 99 < Self.order.firstIndex(of: b) ?? 99
        }
        TabScroll {
            Card(title: "ข้อมูลของคุณอยู่ที่ไหน") {
                KV(k: "ฐานข้อมูล", v: p.str("db_path") ?? "–")
                KV(k: "เข้ารหัสบนเครื่อง", v: p.bool("encrypted") == true ? "เปิด · AES-256-GCM · กุญแจใน \(p.str("key_location") ?? "")" : "ปิด")
                KV(k: "ปิดบังก่อนส่ง cloud", v: p.bool("redact") == true
                    ? "เปิด · เลขบัตรประชาชน เบอร์โทร อีเมล บัญชี บัตรเครดิต + ช่องโปรไฟล์ที่ตั้งเป็น \"ปิดบัง\""
                    : "เฉพาะช่องโปรไฟล์ที่ตั้งเป็น \"ปิดบัง\"")
                KV(k: "ภาพกล้องเบื้องหลัง", v: p.bool("vision_llm") == true ? "ส่งให้ LLM ตอนเฝ้าดู/สรุปเหตุการณ์" : "ไม่ส่ง — ใช้ผลตรวจจับบนเครื่อง")
                let cloud = p.strs("cloud_models")
                KV(k: "ข้อความที่ถามถูกส่งไป", v: cloud.isEmpty ? "ไม่มี (ยังไม่ได้ใส่คีย์ cloud)" : cloud.joined(separator: ", "))
                Text("ประวัติแชท ความจำ โปรไฟล์ ตัวเตือน เก็บบนเครื่องนี้เท่านั้น — สิ่งที่ออกไปคือข้อความของคำขอแต่ละครั้งที่ส่งให้โมเดล cloud ตอบ")
                    .font(.system(size: 11.5)).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                HStack(spacing: 8) {
                    toggle("เข้ารหัสข้อมูล", key: "APRIL_ENCRYPT_DATA", on: p.bool("encrypted") == true)
                    toggle("ปิดบังเลข/เบอร์/อีเมล", key: "APRIL_REDACT_CLOUD", on: p.bool("redact") == true)
                    toggle("ให้ LLM ดูภาพกล้องเบื้องหลัง", key: "APRIL_VISION_LLM", on: p.bool("vision_llm") == true)
                    Spacer()
                }
                Text("ปิดการเข้ารหัส = ข้อมูลถูกถอดกลับเป็นข้อความธรรมดาตอนเริ่มใหม่ · ลบกุญแจออกจาก Keychain = ข้อมูลที่เข้ารหัสอ่านไม่ได้อีก (ส่งออกสำรองไว้ก่อน)")
                    .font(.system(size: 11)).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
            }

            Card(title: "โปรไฟล์ส่วนตัว (\(items.count))") {
                Text("April ใช้ข้อมูลเหล่านี้ตอบให้ตรงตัวคุณ — บอกเองก็ได้ เช่น “แม่ชื่อสมศรี เบอร์ 081…” แล้ว April จะบันทึกลงช่องให้")
                    .font(.system(size: 12)).foregroundStyle(Theme.muted)
                ForEach(categories, id: \.self) { cat in
                    let rows = items.filter { $0.str("category") == cat }
                    if !rows.isEmpty {
                        Text(cat).font(.system(size: 12, weight: .semibold)).foregroundStyle(Theme.accent).padding(.top, 6)
                        ForEach(Array(rows.enumerated()), id: \.offset) { _, it in row(it) }
                    }
                }
                Divider().overlay(Theme.line).padding(.vertical, 4)
                HStack(spacing: 8) {
                    Picker("", selection: $newCategory) { ForEach(categories, id: \.self) { Text($0).tag($0) } }
                        .labelsHidden().frame(width: 170)
                    TextField("ชื่อช่อง เช่น วันเกิด", text: $newLabel).textFieldStyle(.roundedBorder).frame(width: 170)
                    TextField("ค่า", text: $newValue).textFieldStyle(.roundedBorder).onSubmit(add)
                    Picker("", selection: $newShare) {
                        Text("ตามหมวด (\(label(model.profile.obj("categories").str(newCategory))))").tag("")
                        ForEach(Self.levels, id: \.0) { Text($0.1).tag($0.0) }
                    }
                    .labelsHidden().frame(width: 190)
                    Button("เพิ่ม", action: add).buttonStyle(AccentButtonStyle())
                        .disabled(newLabel.trimmingCharacters(in: .whitespaces).isEmpty || newValue.trimmingCharacters(in: .whitespaces).isEmpty)
                }
                VStack(alignment: .leading, spacing: 2) {
                    ForEach(Self.levels, id: \.0) { l in
                        Text("\(l.1): \(l.2)").font(.system(size: 11)).foregroundStyle(Theme.muted)
                    }
                }
            }

            Card(title: "ทดลอง: ข้อความนี้ cloud จะเห็นอะไร") {
                HStack {
                    TextField("พิมพ์ข้อความที่มีข้อมูลส่วนตัว", text: $sample).textFieldStyle(.roundedBorder).onSubmit { model.previewRedact(sample) }
                    Button("ดู") { model.previewRedact(sample) }.buttonStyle(QuietButtonStyle())
                }
                if let r = model.redactPreview {
                    Text(r.str("sent") ?? "").font(.system(size: 12.5, design: .monospaced)).foregroundStyle(Theme.ink)
                        .textSelection(.enabled).padding(8).frame(maxWidth: .infinity, alignment: .leading)
                        .background(Theme.accentSoft, in: RoundedRectangle(cornerRadius: 8))
                    let found = r.arr("found")
                    Text(found.isEmpty ? "ไม่มีข้อมูลที่ถูกปิดบัง" : "ปิดไว้ \(found.count) จุด — คำตอบที่กลับมาถูกแปลงเป็นค่าจริงบนเครื่องก่อนถึงคุณ")
                        .font(.system(size: 11.5)).foregroundStyle(Theme.muted)
                }
            }

            Card(title: "ข้อมูลทั้งหมด") {
                let c = p.obj("counts")
                KV(k: "มีอยู่", v: "โปรไฟล์ \(Fmt.count(c.num("profile"))) · ความจำ \(Fmt.count(c.num("notes"))) · บทสนทนา \(Fmt.count(c.num("sessions"))) · ตัวเตือนที่รอ \(Fmt.count(c.num("reminders_pending")))")
                HStack {
                    Button { model.exportData() } label: { Label("ส่งออกทั้งหมด (.json)", systemImage: "square.and.arrow.up") }
                        .buttonStyle(QuietButtonStyle())
                    Spacer()
                    Button { confirmWipe = true } label: { Label("ลบข้อมูลส่วนตัวทั้งหมด", systemImage: "trash") }
                        .buttonStyle(QuietButtonStyle()).foregroundStyle(Theme.danger)
                }
                Text("ไฟล์ที่ส่งออกไม่เข้ารหัส — เก็บไว้ในที่ปลอดภัย · ลบทั้งหมด = ประวัติแชท ความจำ โปรไฟล์ ตัวเตือน ประกาศ และ log หายถาวร (ค่าตั้งและคีย์ยังอยู่)")
                    .font(.system(size: 11)).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
            }
        }
        .confirmationDialog("ลบข้อมูลส่วนตัวทั้งหมดของ \(Edition.appName)?", isPresented: $confirmWipe) {
            Button("ลบทั้งหมด — กู้คืนไม่ได้", role: .destructive) { model.wipeData() }
            Button("ส่งออกก่อน") { model.exportData() }
            Button("ยกเลิก", role: .cancel) {}
        } message: {
            Text("ประวัติแชท ความจำ โปรไฟล์ ตัวเตือน ประกาศ และ log จะถูกลบถาวร")
        }
    }

    static let order = ["ตัวตน", "ครอบครัว", "ที่อยู่และการติดต่อ", "สุขภาพ", "การเงิน", "งาน", "ความชอบ", "อื่นๆ"]

    private func label(_ level: String?) -> String { Self.levels.first { $0.0 == level }?.1 ?? "ส่งให้โมเดล" }

    private func row(_ it: JSON) -> some View {
        let id = Int(it.num("id") ?? 0)
        let share = it.str("share") ?? "share"
        return HStack(spacing: 10) {
            Text(it.str("label") ?? "").font(.system(size: 12.5, weight: .medium)).frame(width: 150, alignment: .leading)
            Text(it.str("value") ?? "").font(.system(size: 12.5)).foregroundStyle(Theme.ink).textSelection(.enabled)
                .lineLimit(2).frame(maxWidth: .infinity, alignment: .leading)
            Picker("", selection: Binding(get: { share }, set: { v in
                model.saveProfile(["id": id, "category": it.str("category") ?? "", "label": it.str("label") ?? "",
                                   "value": it.str("value") ?? "", "share": v])
            })) { ForEach(Self.levels, id: \.0) { Text($0.1).tag($0.0) } }
                .labelsHidden().frame(width: 150)
                .help(Self.levels.first { $0.0 == share }?.2 ?? "")
            Button { model.deleteProfile(id) } label: { Image(systemName: "trash") }
                .buttonStyle(.borderless).foregroundStyle(Theme.muted).help("ลบช่องนี้")
        }
        .padding(.vertical, 2)
    }

    private func toggle(_ title: String, key: String, on: Bool) -> some View {
        Button { model.saveEnv([key: on ? "false" : "true"]) } label: {
            Label(title, systemImage: on ? "checkmark.square.fill" : "square")
        }
        .buttonStyle(QuietButtonStyle())
    }

    private func add() {
        let l = newLabel.trimmingCharacters(in: .whitespaces), v = newValue.trimmingCharacters(in: .whitespaces)
        guard !l.isEmpty, !v.isEmpty else { return }
        var body: JSON = ["category": newCategory, "label": l, "value": v]
        if !newShare.isEmpty { body["share"] = newShare }
        model.saveProfile(body)
        newLabel = ""; newValue = ""; newShare = ""
    }
}
