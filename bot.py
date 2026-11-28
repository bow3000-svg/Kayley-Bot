#!/usr/bin/env python3
import os, sys, json, random, base64, io, re
from datetime import datetime, date
import requests
from PIL import Image

ROOT = os.path.dirname(os.path.abspath(__file__))
API  = "https://api.venice.ai/api/v1"
KEY  = os.environ["VENICE_API_KEY"].strip()
TG   = os.environ["TELEGRAM_BOT_TOKEN"].strip()
if TG.lower().startswith("bot"):
    TG = TG[3:]
CHAT = os.environ["TELEGRAM_CHAT_ID"].strip()
STATE = os.path.join(ROOT, "state.json")
H    = {"Authorization": f"Bearer {KEY}", "Content-Type": "application/json"}

TEXT_MODEL  = os.environ.get("TEXT_MODEL", "venice-uncensored-1-2")
DAILY_TARGET = int(os.environ.get("DAILY_TARGET", 5))
QUIET = (1, 7)
PERSONA = open(os.path.join(ROOT, "persona.txt")).read()

APPEARANCE = (
    "22-year-old woman, long straight platinum blonde hair with darker roots, heavy tan, green eyes, "
    "flirty expression, gold hoop earrings, thin gold chain, stacked bangles, "
    "slim, narrow waist, wide hips, thick thighs, full natural bust"
)
APPEARANCE_SHORT = (
    "22-year-old platinum blonde woman, heavy tan, green eyes, "
    "slim, narrow waist, wide hips, thick thighs, full bust"
)
GLASSES = "clear round glasses"

NEG_FULL = ("studio lighting, airbrushed, plastic skin, beauty filter, extra fingers, "
            "warped hands, text, watermark, bolt-on implants, spherical breasts, "
            "HDR, hazy bloom, golden glow, wide-angle distortion, over-smoothed")

NEG_SHORT = ("plastic skin, extra fingers, warped hands, text, watermark, "
             "HDR, hazy bloom, golden glow, wide-angle distortion")

CAMERA = ("iPhone 18 Pro, 26mm lens, f/1.8, ambient light only, 1/60s, "
          "slight under-exposure, visible pores, fine skin texture, unretouched")

LIGHTS = {
    "morning": ["hard window light from the left", "dim room, one bare bulb"],
    "midday": ["flat fluorescent overhead", "harsh noon sun, deep shadows"],
    "evening": ["warm lamp behind her, room otherwise dark", "single overhead kitchen light"],
    "late": ["bedside lamp only, most of the room black", "phone screen lighting her face"],
}

SCENES = {
    "morning": ["waking up, hair messy, sheets tangled", "first coffee, still in a tee",
                "getting dressed, closet open", "brushing teeth, bathroom mirror",
                "balcony, cigarette, cold out"],
    "midday": ["dressing room, three hangers, undecided", "car, parked, coffee in the cupholder",
               "gym locker room, post-workout flush", "Roscoe's booth, half-eaten fries",
               "grocery aisle, too warm"],
    "evening": ["cooking, stove on, wine poured", "just out of the shower, towel",
                "getting ready to go out, mirror", "bar bathroom, low light",
                "on the couch, blanket, film credits"],
    "late": ["in bed, lamp on, one knee up", "climbing in, phone on the pillow",
             "hallway mirror, last check before bed", "windowsill, city dark outside"],
}

def pick_models(preferred):
    r = requests.get(f"{API}/models?type=image", headers=H, timeout=60)
    data = r.json().get("data", [])
    ok = []
    for m in data:
        spec = m.get("model_spec") or {}
        if spec.get("supportsStyleReferences"):
            ok.append((m["id"], spec.get("maxStyleReferences") or 1))
    print("eligible models:", ok)
    if not ok:
        print("NO model supports style references"); sys.exit(1)
    ids = [i for i, _ in ok]
    if preferred in ids:
        ids.remove(preferred); ids.insert(0, preferred)
    limit = min(l for _, l in ok)
    return ids, limit

def load_state():
    try:
        return json.load(open(STATE))
    except Exception:
        return {"sent": []}

def save_state(s):
    json.dump(s, open(STATE, "w"), indent=1)

def hour_bucket(h):
    if 5 <= h < 11:  return "morning"
    if 11 <= h < 17: return "midday"
    if 17 <= h < 22: return "evening"
    return "late"

def pick_scene(bucket):
    recent = {e["scene"] for e in load_state()["sent"][-30:]}
    pool = [s for s in SCENES[bucket] if s not in recent] or SCENES[bucket]
    return random.choice(pool)

def fired_today():
    today = date.today().isoformat()
    return sum(1 for e in load_state()["sent"] if e["ts"].startswith(today))

def should_fire(now):
    if QUIET[0] <= now.hour < QUIET[1]:
        return False
    left = DAILY_TARGET - fired_today()
    if left <= 0:
        return False
    hours_left = max(1, 22 - now.hour) if now.hour < 22 else 1
    return random.random() < (left / hours_left) * 1.15

def ref_b64(path, maxpx=1024):
    im = Image.open(path).convert("RGB")
    im.thumbnail((maxpx, maxpx))
    buf = io.BytesIO(); im.save(buf, "JPEG", quality=88)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()

def script(scene, bucket, glasses):
    r = requests.post(f"{API}/chat/completions", headers=H, json={
        "model": TEXT_MODEL, "temperature": 0.95,
        "messages": [
            {"role": "system", "content": PERSONA},
            {"role": "user", "content":
                f"It's {datetime.now():%H:%M} on a {datetime.now():%A}. "
                f"Scene: {scene}. Glasses: {'on' if glasses else 'off'}. Write the JSON."}],
    }, timeout=90)
    r.raise_for_status()
    txt = r.json()["choices"][0]["message"]["content"]
    txt = re.sub(r"^```(?:json)?|```$", "", txt.strip(), flags=re.M).strip()
    return json.loads(txt)

def shoot(prompt, refs, models, bucket):
    for model in models:
        for short in (False, True):
            look = APPEARANCE_SHORT if short else APPEARANCE
            tail = "no flash" if short else CAMERA
            light = random.choice(LIGHTS[bucket])
            payload = {
                "model": model,
                "prompt": f"{look}, {prompt}, {light}, {tail}",
                "negative_prompt": NEG_SHORT if short else NEG_FULL,
                "aspect_ratio": "3:4", "safe_mode": False,
                "seed": random.randint(100000, 999999),
                "style_references": refs,
            }
            r = requests.post(f"{API}/image/generate", headers=H, json=payload, timeout=240)
            if r.status_code == 200:
                imgs = r.json().get("images") or []
                if imgs:
                    print("ok:", model, "short:", short)
                    return base64.b64decode(imgs[0])
                print("empty:", model); continue
            msg = ""
            try:
                msg = r.json().get("error", "")
            except Exception:
                msg = r.text[:120]
            print(f"fail {model} short={short}: {r.status_code} {msg[:120]}")
    return None

def verify_bot():
    print("token len:", len(TG), "prefix:", TG[:12])
    print("chat:", repr(CHAT))
    r = requests.get(f"https://api.telegram.org/bot{TG}/getMe", timeout=30)
    print("getMe:", r.status_code, r.text[:200])
    if r.status_code != 200:
        print("BAD TOKEN — repaste TELEGRAM_BOT_TOKEN, no spaces, no 'bot' prefix")
        sys.exit(1)
        
def send(caption, jpg):
    r = requests.post(f"https://api.telegram.org/bot{TG}/sendPhoto",
                      data={"chat_id": CHAT, "caption": caption[:1024]},
                      files={"photo": ("selfie.jpg", jpg, "image/jpeg")}, timeout=120)
    print("tg:", r.status_code, r.text[:300])
    if r.status_code != 200:
        raise RuntimeError("telegram rejected")

def diag():
    print("chat_id:", repr(CHAT), "len:", len(CHAT))
    print("token len:", len(TG), "prefix:", TG[:10])
    me = requests.get(f"https://api.telegram.org/bot{TG}/getMe", timeout=30)
    print("getMe:", me.status_code, me.text[:300])
    r = requests.post(f"https://api.telegram.org/bot{TG}/sendMessage",
                      data={"chat_id": CHAT, "text": "diag"}, timeout=30)
    print("send:", r.status_code, r.text[:400])
    sys.exit(0 if r.ok else 1)

def main():
    now = datetime.now()
    if "--diag" in sys.argv:
        diag()
    force = "--once" in sys.argv
    if not force and not should_fire(now):
        print(now, "skip — left today:", DAILY_TARGET - fired_today()); sys.exit(0)

    models, limit = pick_models(os.environ.get("IMAGE_MODEL", ""))
    print("order:", models, "refs cap:", limit)

    refs = []
    for name in ("face.jpg", "body.jpg", "glasses.jpg", "smile.jpg")[:limit]:
        p = os.path.join(ROOT, "her", name)
        if os.path.exists(p):
            refs.append({"image": ref_b64(p), "strength": 0.62})
    if not refs:
        print("no references in her/"); sys.exit(1)
    print("refs loaded:", len(refs))

    bucket = hour_bucket(now.hour)
    scene  = pick_scene(bucket)
    glasses = random.random() < 0.5
    try:
        s = script(scene, bucket, glasses)
    except Exception as e:
        print("script fail:", e); sys.exit(1)
    print("script ok:", s.get("caption"))

    full = f"{s['image_prompt']}, wearing {GLASSES}" if glasses else s["image_prompt"]
    jpg = shoot(full, refs, models, bucket)
    if not jpg:
        print("ALL MODELS FAILED"); sys.exit(1)

    try:
        send(s["caption"], jpg)
    except Exception as e:
        print("telegram fail:", e); sys.exit(1)
    print("telegram ok")

    st = load_state()
    st["sent"].append({"ts": now.isoformat(), "bucket": bucket, "scene": scene,
                       "caption": s["caption"], "prompt": full})
    save_state(st)
    print(now, "sent:", scene, "|", s["caption"])

if __name__ == "__main__":
    main()
