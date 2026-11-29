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

LOOK = ("platinum blonde, heavy tan, long oval face, narrow jaw, medium not-full lips, "
        "athletic, narrow waist, wide hips, thick thighs, full natural bust")
GLASSES = "clear round glasses"

EDIT_MODEL = "grok-imagine-image-2-0-edit"
EDIT_MODELS = ["seedream-v5-5-edit", "qwen-edit-uncensored", "seedream-v4-edit",
               "firered-image-edit", "flux-3-image-edit", "grok-imagine-image-2-0-edit",
               "krea-3-edit", "mai-image-2-7-edit", "nano-banana-2-1-edit"]

BASES = {
    "morning": ["base_lingerie.jpg", "base_bed.jpg", "base_stand.jpg"],
    "midday": ["base_stand.jpg", "base_out.jpg", "base_car.jpg", "base_lingerie.jpg"],
    "evening": ["base_lingerie.jpg", "base_out.jpg", "base_smile.jpg"],
    "late": ["base_lingerie.jpg", "base_rear.jpg", "base_bed2.jpg"],
}

SCENES = {
    "morning": ["waking up, hair messy, sheets tangled", "first coffee, still in a tee",
                "getting dressed, closet open", "brushing teeth, bathroom mirror",
                "balcony, cigarette, cold out", "making the bed badly",
                "cereal over the sink", "waiting for the kettle", "pulling on jeans",
                "phone in bed, half awake", "sunrise through the blinds",
                "toast in her mouth, running late"],
    "midday": ["dressing room, three hangers, undecided", "car, parked, coffee in the cupholder",
               "gym locker room, post-workout flush", "Roscoe's booth, half-eaten fries",
               "grocery aisle, too warm", "thrift store racks, holding up a dress",
               "trying on boots, sitting on the floor", "walking the block, sun out",
               "just back from a run, hands on knees", "reading in the park, book open",
               "folding laundry on the couch", "sandwich at the counter"],
    "evening": ["cooking, stove on, wine poured", "just out of the shower, towel",
                "getting ready to go out, mirror", "bar bathroom, low light",
                "on the couch, blanket, film credits", "stirring pasta, tasting it",
                "porch, one drink, warm out", "doing her makeup, ring light",
                "walking home, streetlights", "flopped on the bed, still dressed",
                "takeout containers on the floor", "reading, curled sideways in a chair"],
    "late": ["in bed, lamp on, one knee up", "climbing in, phone on the pillow",
             "hallway mirror, last check before bed", "windowsill, city dark outside",
             "bed, laptop open and ignored", "sheet pulled up, one leg out",
             "brushing her hair out", "kitchen, fridge light, midnight snack",
             "scrolling, lying on her stomach", "candle lit, room dim",
             "stretching on the floor", "just the lamp and her"],
}

LIGHTS = {
    "morning": ["hard window light from the left", "dim room, one bare bulb"],
    "midday": ["flat fluorescent overhead", "harsh noon sun, deep shadows"],
    "evening": ["warm lamp behind her, room otherwise dark", "single overhead kitchen light"],
    "late": ["bedside lamp only, most of the room black", "phone screen lighting her face"],
}

OUTFITS = {
    "morning": ["an oversized tee and nothing else", "tiny shorts and a bralette",
                "a towel, just out of the shower"],
    "midday": ["a sports bra and leggings", "a crop top and denim cutoffs",
               "a bikini top and shorts"],
    "evening": ["a slip dress with no bra", "a bralette and a short skirt", "a bikini"],
    "late": ["an oversized tee and nothing else", "lingerie", "just a sheet"],
}

REVEAL = ["fitted and low-cut, cleavage showing, midriff bare",
          "very little on, lots of skin, collarbones, stomach and thigh visible",
          "barely dressed, bra or bikini only, hip and thigh showing, soft and suggestive"]
REVEAL_W = [2, 3, 3]

def verify_bot():
    print("token len:", len(TG), "prefix:", TG[:12])
    print("chat:", repr(CHAT))
    r = requests.get(f"https://api.telegram.org/bot{TG}/getMe", timeout=30)
    print("getMe:", r.status_code, r.text[:200])
    if r.status_code != 200:
        print("BAD TOKEN — repaste TELEGRAM_BOT_TOKEN, no spaces, no 'bot' prefix")
        sys.exit(1)

def pick_edit_models(preferred):
    order = list(dict.fromkeys(([preferred] if preferred else []) + EDIT_MODELS))
    print("order:", order)
    return order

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
    last = {}
    for i, e in enumerate(load_state()["sent"]):
        if e["bucket"] == bucket:
            last[e["scene"]] = i
    pool = SCENES[bucket]
    unseen = [s for s in pool if s not in last]
    if unseen:
        return random.choice(unseen)
    ranked = sorted(pool, key=lambda s: last.get(s, -1))
    return random.choice(ranked[:max(2, len(ranked) // 3)])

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

def ref_b64(path, maxpx=1280):
    im = Image.open(path).convert("RGB")
    im.thumbnail((maxpx, maxpx))
    buf = io.BytesIO(); im.save(buf, "JPEG", quality=90)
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

def shoot(scene_prompt, base_b64, models, light, outfit, reveal):
    for model in models:
        payload = {
            "model": model,
            "image": base_b64,
            "prompt": (
                "prompt": (
                f"The same woman as the base photo. Do not change her facial structure. "
                f"Her face must match exactly: long oval face, narrow jaw, medium not-full lips, "
                f"green eyes. Same body, same skin tone. "
                f"Her clothing is completely different from the base photo: {outfit}. "
                f"One top and one bottom only, simple and clean. {reveal}. "
                f"New photo: {scene_prompt}. {light}. "
                f"She is posing for him and knows it, flirty, playing to the camera. "
                f"The phone is in one hand and nothing else is in that hand. "
                f"A single phone only, no duplicate hands or arms. "
                f"One person only. No out-of-focus shoulder, arm or head in the foreground. "
                f"No mirror unless the scene calls for one; if there is one, the reflection "
                f"shows a different angle, never a duplicate of the pose. "
                f"Five fingers, correct anatomy. "
                f"Candid phone-camera look, ambient light, visible pores and skin texture, "
                f"unretouched. Her face again: long oval, narrow jaw, medium lips."
            ),
            "aspect_ratio": "3:4",
            "safe_mode": False,
            "output_format": "jpeg",
        }
        r = requests.post(f"{API}/image/edit", headers=H, json=payload, timeout=240)
        if r.status_code == 200 and r.content:
            print("ok:", model)
            return r.content
        msg = ""
        try:
            msg = r.json().get("error", "")
        except Exception:
            msg = r.text[:120]
        print(f"fail {model}: {r.status_code} {msg[:120]}")
    return None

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
    verify_bot()
    if "--diag" in sys.argv:
        diag()
    force = "--once" in sys.argv
    if not force and not should_fire(now):
        print(now, "skip — left today:", DAILY_TARGET - fired_today()); sys.exit(0)

    models = pick_edit_models(os.environ.get("EDIT_MODEL") or EDIT_MODEL)

    bucket = hour_bucket(now.hour)
    pool = [n for n in BASES[bucket] if os.path.exists(os.path.join(ROOT, "her", n))]
    if not pool:
        pool = sorted(n for n in os.listdir(os.path.join(ROOT, "her"))
                      if n.startswith("base_"))
        print("fallback pool:", pool)
    if not pool:
        print("no base images at all"); sys.exit(1)
    base = os.path.join(ROOT, "her", random.choice(pool))
    print("base:", os.path.basename(base))

    scene  = pick_scene(bucket)
    glasses = random.random() < 0.5
    try:
        s = script(scene, bucket, glasses)
    except Exception as e:
        print("script fail:", e); sys.exit(1)
    print("script ok:", s.get("caption"))

    full = f"{s['image_prompt']}, wearing {GLASSES}" if glasses else s["image_prompt"]
    jpg = shoot(full, ref_b64(base), models, random.choice(LIGHTS[bucket]),
                random.choice(OUTFITS[bucket]), random.choices(REVEAL, REVEAL_W)[0])
    if not jpg:
        print("ALL EDIT MODELS FAILED"); sys.exit(1)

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