# คำสั่งของ blender-kiln (ฉบับย่อ)

มีคำสั่งอยู่ 2 แบบ ใช้คนละที่กัน:

| แบบ | พิมพ์ที่ไหน | ใช้ทำอะไร |
|---|---|---|
| `/kiln ...` | ช่องแชทของ Claude Code | สร้างและแก้โมเดล |
| `py plugin\studio\studio.py ...` | PowerShell ที่โฟลเดอร์ `blender-kiln` | เปิด/ปิด Kiln Studio (หน้าเว็บดูโมเดล) |

บน macOS และ Linux ใช้ `python3` แทน `py` และใช้ `/` แทน `\`

## เปิด/ปิด

### Kiln Studio

| ต้องการ | คำสั่ง |
|---|---|
| เปิด | `py plugin\studio\studio.py` |
| ดูว่าเปิดอยู่ไหม | `py plugin\studio\studio.py status` |
| ปิด | `py plugin\studio\studio.py stop` |

- เปิดแล้วเบราว์เซอร์จะขึ้นมาเอง ปกติอยู่ที่ <http://127.0.0.1:4840/>
- Studio ทำงานอยู่เบื้องหลัง ปิดแท็บเบราว์เซอร์แล้วก็ยังไม่หยุด ต้องสั่ง `stop`
- ถ้าเปิดอยู่แล้ว สั่งเปิดซ้ำจะได้หน้าเดิม ไม่เปิดซ้อน
- หลังแก้โค้ดของ Studio ให้ `stop` แล้วเปิดใหม่

ตัวเลือกตอนเปิด (มีคำว่า `open` นำหน้า):

| ตัวเลือก | ผล |
|---|---|
| `open C:\งาน\โปรเจกต์อื่น` | ดูโมเดลในโฟลเดอร์อื่น (ตอนปิดใช้ `stop --root` ตามด้วยโฟลเดอร์เดียวกัน) |
| `open --port 5000` | เลือกพอร์ตเอง |
| `open --no-open` | ไม่ต้องเปิดเบราว์เซอร์ |

### Blender

| ต้องการ | วิธี |
|---|---|
| เปิดพร้อมเชื่อมกับ Claude | `py plugin\tools\open_blender.py` |
| ปิด | บันทึกงาน แล้วปิดหน้าต่าง Blender ตามปกติ |

ปกติไม่ต้องสั่งเอง เพราะ `/kiln` จะเปิด Blender ให้เมื่อต้องใช้ ส่วนการดูโมเดลใน Studio ไม่ต้องเปิด Blender

## คำสั่งในแชท Claude Code

ถ้าพิมพ์ `/kiln` แล้วไม่ขึ้น ให้ใช้ชื่อเต็ม `/blender-kiln:kiln`

| คำสั่ง | ใช้ทำอะไร |
|---|---|
| `/kiln <รายละเอียด>` | สร้างโมเดล 1 ชิ้น ตั้งแต่ต้นจนส่งออกไฟล์ |
| `/kiln batch` | วางแผนสร้างหลายชิ้น ได้เป็นไฟล์รายการงาน |
| `/kiln batch run <โฟลเดอร์>` | สร้างตามรายการ ทีละชิ้นจนครบ (`--all` ทำใหม่ทุกชิ้น, `--asset <ชื่อ>` ทำเฉพาะชิ้น) |
| `/kiln studio` | เปิด Studio และแก้โมเดลตามโน้ตที่ปักไว้ (`/kiln studio <โมเดล>` เฉพาะตัว) |
| `/kiln status` | ดูว่างานถึงขั้นไหนแล้ว |
| `/kiln search` | ค้นหาโมเดลจาก Poly Haven และ Sketchfab |
| `/kiln inspect <ไฟล์>` | ดูข้อมูลไฟล์ 3D เช่น จำนวนโพลิกอน วัสดุ ขนาด |
| `/kiln cleanup` | ซ่อมและจัดระเบียบ mesh |
| `/kiln texture` | ใส่พื้นผิวให้โมเดลที่ยังไม่มี |
| `/kiln animate` | ทำแอนิเมชัน |
| `/kiln optimize <ไฟล์>` | ลดขนาดไฟล์ GLB |
| `/kiln convert` | แปลงไฟล์ เช่น GLB เป็น FBX หรือ USDZ |
| `/kiln setup` | ตรวจเครื่องและช่วยติดตั้งสิ่งที่ขาด |
| `/kiln models` | ดูหรือเปลี่ยน AI ที่ช่วยสร้างโมเดล (ไม่บังคับใช้) |
| `/kiln help` | แสดงคำสั่งทั้งหมด |

ตัวอย่าง:

```text
/kiln สร้างถังไม้แบบ low-poly สำหรับ Unity (FBX)
```

## คำสั่งอื่นใน PowerShell

บน Windows ให้พิมพ์บรรทัดนี้ก่อน 1 ครั้งต่อหน้าต่าง ไม่อย่างนั้นบางคำสั่งจะล้มเมื่อโน้ตเป็นภาษาไทย (การเปิด/ปิด Studio ไม่ต้องใช้):

```powershell
$env:PYTHONUTF8 = '1'
```

`<โมเดล>` คือชื่อที่ได้จากคำสั่ง `list` เช่น `generated-assets/platform`

| คำสั่ง | ใช้ทำอะไร |
|---|---|
| `py plugin\studio\studio.py list` | รายชื่อโมเดลทั้งหมด |
| `py plugin\studio\studio.py notes` | โมเดลที่ยังมีโน้ตค้าง |
| `py plugin\studio\studio.py show <โมเดล>` | ไฟล์ ข้อมูล และโน้ตของโมเดล |
| `py plugin\studio\studio.py history <โมเดล>` | ประวัติการแก้ไข |
| `py plugin\studio\studio.py checks <โมเดล>` | ผลตรวจคุณภาพ |
| `py plugin\studio\studio.py config` | ดูค่าตั้งของโปรเจกต์ (เปลี่ยนด้วย `config ชื่อ=ค่า`) |
| `py plugin\tools\export_outputs.py <โฟลเดอร์โมเดล> game` | ทำ FBX และ `Textures/` สำหรับ Unity/Unreal โดยไม่ใช้ Claude |
| `py plugin\studio\studio.py --help` | คำสั่งทั้งหมดของ Studio |

การโหลดหลายโมเดลเป็น zip เดียวทำในหน้า Studio ไม่มีคำสั่งแยก

## ถ้าเปิดไม่ได้

| อาการ | วิธีแก้ |
|---|---|
| `Python was not found` | พิมพ์ `py` แทน `python` ถ้ายังไม่ได้ให้ติดตั้ง Python 3 |
| `can't open file ... studio.py` | ยังไม่ได้อยู่ในโฟลเดอร์ `blender-kiln` ให้ `cd` เข้าไปก่อน |
| `UnicodeDecodeError` | พิมพ์ `$env:PYTHONUTF8 = '1'` แล้วสั่งใหม่ |
| Claude ต่อ Blender ไม่ได้ | สั่ง `py plugin\tools\open_blender.py` แล้วอ่านข้อความที่ขึ้น |

รายละเอียดเต็มอยู่ใน [README](../README.md) และ [คู่มือ Kiln Studio](../plugin/references/studio.md) (ภาษาอังกฤษ)
