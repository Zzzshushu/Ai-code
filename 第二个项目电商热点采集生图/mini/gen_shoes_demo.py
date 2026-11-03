import sys
from pathlib import Path
sys.path.insert(0, r"E:\Ai code\第二个项目电商热点采集生图")
from hotshot import imagegen

OUT = Path(r"E:\Ai code\第二个项目电商热点采集生图\data\women_shoes_demo")
OUT.mkdir(parents=True, exist_ok=True)
shoes = [
    ("尖头细跟高跟鞋", "白色"),
    ("厚底老爹鞋", "米白"),
    ("小白鞋", "白色"),
    ("乐福鞋", "黑色"),
    ("短靴", "棕色"),
    ("蝴蝶结单鞋", "粉色"),
]
ok = 0
for i, (name, color) in enumerate(shoes, 1):
    prompt = (f"电商白底主图，一双{color}女士{name}，45度侧视角，完整展示鞋型，"
              "细腻皮革质感，柔和均匀影棚布光，鞋底浅灰投影，无文字无水印无logo，高清商业摄影")
    result = imagegen.generate(prompt, None, model="Kwai-Kolors/Kolors")
    if result.ok:
        p = OUT / f"shoe_{i}.jpg"
        p.write_bytes(result.images[0])
        ok += 1
        print(i, name, "OK", p.stat().st_size // 1024, "KB")
    else:
        print(i, name, "FAIL", result.error[:120])
print("done", ok, "/", len(shoes))