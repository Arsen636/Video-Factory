import os
import json
import logging
import asyncio
import requests
import random
import time
import re
import textwrap
import gc
import threading
from http.server import HTTPServer, BaseHTTPRequestHandler

import yt_dlp
import edge_tts
from gtts import gTTS

try:
    from moviepy import (
        ColorClip, CompositeVideoClip, TextClip, 
        AudioFileClip, VideoFileClip, concatenate_videoclips
    )
    MOVIEPY_AVAILABLE = True
except Exception:
    MOVIEPY_AVAILABLE = False

# ----------------------------------------------------------------------
# 1. НАСТРОЙКИ И ГЛОБАЛЬНЫЕ ПЕРЕМЕННЫЕ
# ----------------------------------------------------------------------
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
GROQ_URL = os.getenv("GROQ_URL", "https://api.groq.com/openai/v1/chat/completions")
MODEL_NAME = "qwen/qwen3.8-27b"

BOT1_USERNAME = os.getenv("BOT1_USERNAME", "market_analyst_1_bot")
BOT2_USERNAME = os.getenv("BOT2_USERNAME", "Custdev_research_bot")
BOT_TOKEN = os.getenv("BOT_TOKEN", "")
ADMIN_CHAT_ID = os.getenv("ADMIN_CHAT_ID", "")

PROXY_URL = os.getenv("PROXY_URL", "")
COOKIES_TEXT = os.getenv("YOUTUBE_COOKIES", "")

# Глобальный замок для предотвращения параллельного рендеринга (Защита RAM)
RENDER_LOCK = asyncio.Lock()

VIRAL_TG_CHANNELS = [
    "ai_news_kazakhstan",
    "startup_ideas_ai",
    "automation_biz_2026"
]

OUTPUT_DIR = os.path.join(os.getcwd(), "rendered_videos")
BG_DIR = os.path.join(os.getcwd(), "backgrounds")
AUDIO_DIR = os.path.join(os.getcwd(), "extracted_audio")
os.makedirs(OUTPUT_DIR, exist_ok=True)
os.makedirs(BG_DIR, exist_ok=True)
os.makedirs(AUDIO_DIR, exist_ok=True)

FONT_PATH = os.path.join(os.getcwd(), "DejaVuSans-Bold.ttf")
FONT_DOWNLOAD_URL = os.getenv("FONT_DOWNLOAD_URL", "[suspicious link removed]")

def ensure_unicode_font():
    if not os.path.exists(FONT_PATH) and FONT_DOWNLOAD_URL:
        try:
            r = requests.get(FONT_DOWNLOAD_URL, timeout=20)
            if r.status_code == 200:
                with open(FONT_PATH, "wb") as f:
                    f.write(r.content)
                logging.info("✅ Шрифт DejaVuSans загружен!")
        except Exception as e:
            logging.warning(f"⚠️ Ошибка загрузки шрифта: {e}")

def fix_speech_phonetics(text: str) -> str:
    clean_text = text.replace('\u0301', '')
    clean_text = re.sub(r'24/7', '24 на 7', clean_text, flags=re.IGNORECASE)
    clean_text = re.sub(r'24\s*/\s*7', '24 на 7', clean_text, flags=re.IGNORECASE)
    clean_text = re.sub(r'\bCRM\b', 'Цэ-Эр-Эм', clean_text, flags=re.IGNORECASE)
    clean_text = re.sub(r'\bцрм\b', 'Цэ-Эр-Эм', clean_text, flags=re.IGNORECASE)
    clean_text = re.sub(r'\bAI\b', 'Эй-Ай', clean_text, flags=re.IGNORECASE)
    
    replacements = {
        "лидо́в": "лидов",
        "лида́ми": "лидами",
        "та́ргете": "таргете",
        "та́ргет": "таргет",
        "нейросе́ти": "нейросети",
        "ле́ндинг": "лендинг"
    }
    for word, fixed in replacements.items():
        pattern = re.compile(re.escape(word), re.IGNORECASE)
        clean_text = pattern.sub(fixed, clean_text)
    return clean_text

def format_caption_text(text: str, max_width: int = 16) -> str:
    lines = textwrap.wrap(text, width=max_width)
    return "\n".join(lines) + "\n "

# ----------------------------------------------------------------------
# 2. HEALTH-CHECK СЕРВЕР
# ----------------------------------------------------------------------
class HealthCheckHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        resp = b"OK"
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(resp)))
        self.end_headers()
        self.wfile.write(resp)

    def log_message(self, format, *args): return

def run_health_check_server():
    port = int(os.getenv("PORT", 8080))
    try:
        server = HTTPServer(("", port), HealthCheckHandler)
        logging.info(f"🌐 Health-check сервер запущен на порту {port}")
        server.serve_forever()
    except Exception as e:
        logging.error(f"❌ Ошибка Health-check сервера: {e}")

# ----------------------------------------------------------------------
# 3. БЕЗОПАСНЫЙ МОДУЛЬ СКАЧИВАНИЯ
# ----------------------------------------------------------------------
def download_tg_video_direct(post_url: str, output_path: str) -> bool:
    try:
        clean_url = post_url.replace("t.me/", "t.me/s/")
        headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
        res = requests.get(clean_url, headers=headers, timeout=10)
        if res.status_code == 200:
            video_srcs = re.findall(r'<video[^>]+src="([^"]+)"', res.text)
            if video_srcs:
                video_download_url = video_srcs[-1]
                if video_download_url.startswith("//"):
                    video_download_url = "https:" + video_download_url
                vr = requests.get(video_download_url, stream=True, timeout=60)
                if vr.status_code == 200:
                    with open(output_path, "wb") as f:
                        for chunk in vr.iter_content(chunk_size=8192):
                            f.write(chunk)
                    logging.info("🚀 Видео из Telegram скачано!")
                    return True
    except Exception: pass
    return False

def download_viral_video_components(video_url: str) -> dict:
    video_filename = f"viral_bg_{random.randint(1000, 9999)}.mp4"
    audio_filename = f"viral_audio_{random.randint(1000, 9999)}.mp3"
    
    video_path = os.path.join(BG_DIR, video_filename)
    audio_path = os.path.join(AUDIO_DIR, audio_filename)
    
    result_data = {"video_path": "", "audio_path": "", "transcript": "", "title": ""}

    if "t.me/" in video_url:
        if download_tg_video_direct(video_url, video_path):
            result_data["video_path"] = video_path

    if not result_data["video_path"] and video_url.startswith("http"):
        ydl_opts = {
            'format': 'best/bestvideo+bestaudio',
            'outtmpl': video_path,
            'quiet': True,
            'no_warnings': True,
            'ignoreerrors': True,
            'nocheckcertificate': True
        }
        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(video_url, download=True)
                if os.path.exists(video_path) and os.path.getsize(video_path) > 0:
                    result_data["video_path"] = video_path
                if info and isinstance(info, dict):
                    result_data["title"] = info.get('title', '')
                    result_data["transcript"] = info.get('description', '')
        except Exception as e:
            logging.warning(f"⚠️ Ошибка yt-dlp (используем локальный фон): {e}")

    if not result_data["video_path"]:
        local_bgs = [os.path.join(BG_DIR, f) for f in os.listdir(BG_DIR) if f.endswith(('.mp4', '.mov'))]
        if local_bgs:
            result_data["video_path"] = random.choice(local_bgs)
            logging.info(f"📁 Использован резервный локальный фон: {result_data['video_path']}")

    logging.info(f"✅ Извлечено символов текста: {len(result_data['transcript'])}")
    return result_data

# ----------------------------------------------------------------------
# 4. ИИ-РЕВЕРС-ИНЖИНИРИНГ (GROQ) — ИСПРАВЛЕНА ИНДЕКСАЦИЯ СПИСКА CHOICES
# ----------------------------------------------------------------------
PROMPT_REVERSE_ENGINEER = """
Ты — вирусолог Reels и Shorts.
Вот тема/транскрипт вирального видео: "{VIRAL_TRANSCRIPT}"

Создай сценарий ролика на языке {LANG_NAME} на 15 секунд про ИИ-автоматизацию бизнеса.
ОБЯЗАТЕЛЬНО заверши cta фразой: "Переходи по ссылке на бота и напиши слово {KEYWORD}!"

ВЫДАЙ СТРОГО JSON:
{{
  "viral_pattern_analyzed": "Структура хука",
  "title": "Заголовок",
  "hook": "Мощный хук",
  "body": ["Тезис 1", "Тезис 2", "Тезис 3"],
  "cta": "Переходи по ссылке на бота и напиши слово {KEYWORD}!",
  "speech_text": "Текст диктора на 12-15 секунд.",
  "keyword": "{KEYWORD}",
  "deep_link_tag": "reels_{KEYWORD_LOWER}_viral"
}}
"""

def generate_script_from_viral_reference(viral_transcript: str, keyword="АНАЛИЗ", lang="ru") -> dict:
    clean_key = GROQ_API_KEY.strip()
    lang_name = "РУССКИЙ" if lang == "ru" else "КАЗАХСКИЙ"

    fallback = {
        "viral_pattern_analyzed": "Парадокс + Цифровое доказательство",
        "title": "Виральная ИИ-Схема 2026",
        "hook": "Вот как ИИ-агенты заменяют 90% рутины!",
        "body": ["Авто-квалификация клиентов", "Ответы 24 на 7 без задержек", "Синхронизация с Цэ-Эр-Эм"],
        "cta": f"Переходи по ссылке на бота и напиши слово {keyword}!",
        "speech_text": f"Вот как ИИ-агенты заменяют 90% рутины! Ответы клиентам 24 на 7 и авто-квалификация лидов. Переходи по ссылке на бота и напиши слово {keyword}!",
        "keyword": keyword,
        "deep_link_tag": f"reels_{keyword.lower()}_viral"
    }

    if not clean_key: return fallback

    try:
        prompt = PROMPT_REVERSE_ENGINEER.format(
            VIRAL_TRANSCRIPT=viral_transcript,
            KEYWORD=keyword,
            KEYWORD_LOWER=keyword.lower(),
            LANG_NAME=lang_name
        )
        headers = {"Authorization": f"Bearer {clean_key}", "Content-Type": "application/json"}
        payload = {
            "model": MODEL_NAME,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0.7,
            "max_tokens": 1000
        }
        res = requests.post(GROQ_URL, json=payload, headers=headers, timeout=25)
        if res.status_code == 200:
            choices = res.json().get("choices", [])
            if choices and len(choices) > 0:
                # ИСПРАВЛЕНИЕ: Точный доступ к первому элементу массива choices[0]
                content = choices[0]["message"]["content"]
                content = content.replace("```json", "").replace("```", "").strip()
                data = json.loads(content)
                if "speech_text" in data:
                    data["speech_text"] = fix_speech_phonetics(data["speech_text"])
                return data
    except Exception as e:
        logging.error(f"❌ Ошибка Groq API: {e}")

    return fallback

# ----------------------------------------------------------------------
# 5. СИНТЕЗ РЕЧИ
# ----------------------------------------------------------------------
async def generate_speech_audio(text: str, output_audio_path: str, lang="ru"):
    voice_list = {
        "ru": ["ru-RU-DmitryNeural", "ru-RU-SvetlanaNeural"],
        "kz": ["kk-KZ-DauletNeural", "kk-KZ-AigulNeural"]
    }
    selected_voices = voice_list.get(lang, voice_list["ru"])
    text_fixed = fix_speech_phonetics(text)
    
    for voice in selected_voices:
        try:
            communicate = edge_tts.Communicate(text_fixed, voice)
            await communicate.save(output_audio_path)
            if os.path.exists(output_audio_path) and os.path.getsize(output_audio_path) > 0:
                logging.info(f"✅ Озвучка Edge-TTS ({voice}) успешна!")
                return
        except Exception:
            await asyncio.sleep(1)

    try:
        gtts_lang = "ru" if lang == "ru" else "kk"
        tts = gTTS(text=text_fixed, lang=gtts_lang)
        tts.save(output_audio_path)
        logging.info("✅ Озвучка gTTS успешно создана!")
    except Exception as e:
        logging.error(f"❌ Ошибка gTTS: {e}")

# ----------------------------------------------------------------------
# 6. МОНТАЖ С ПРЕДВАРИТЕЛЬНЫМ УМЕНЬШЕНИЕМ ИЗБЫТОЧНОГО РАЗРЕШЕНИЯ (RAM-SAFE)
# ----------------------------------------------------------------------
def render_vertical_video(script_data: dict, audio_file: str, output_video_path: str, custom_bg_path: str = None) -> str:
    if not MOVIEPY_AVAILABLE: return ""

    width, height = 540, 960
    audio_clip = AudioFileClip(audio_file)
    total_dur = audio_clip.duration + 0.3

    hook_raw = script_data.get("hook", "Виральный ИИ-Инструмент")
    body_list = script_data.get("body", ["Автоматизация бизнеса", "Рост продаж"])
    cta_raw = script_data.get("cta", "Переходи по ссылке!")

    dur_hook = max(2.5, round(total_dur * 0.3, 2))
    dur_body = max(3.5, round(total_dur * 0.45, 2))
    dur_cta  = max(2.0, round(total_dur - dur_hook - dur_body, 2))

    bg_files = []
    if custom_bg_path and os.path.exists(custom_bg_path):
        bg_files = [custom_bg_path]
    else:
        bg_files = [os.path.join(BG_DIR, f) for f in os.listdir(BG_DIR) if f.endswith(('.mp4', '.mov'))]

    raw_bg, bg_clip = None, None
    clips = []

    try:
        if bg_files:
            try:
                chosen_bg = random.choice(bg_files)
                raw_bg = VideoFileClip(chosen_bg).without_audio()
                
                # ИСПРАВЛЕНИЕ RAM: Сразу уменьшаем тяжелые 1080p/4K фоны до 960p по высоте
                if raw_bg.h > height:
                    raw_bg = raw_bg.resized(height=height)

                if raw_bg.duration >= total_dur:
                    bg_clip = raw_bg.subclipped(0, total_dur)
                else:
                    repeat_count = int(total_dur / raw_bg.duration) + 1
                    looped_bg = concatenate_videoclips([raw_bg] * repeat_count)
                    bg_clip = looped_bg.subclipped(0, total_dur)

                if bg_clip.w > width:
                    bg_clip = bg_clip.cropped(x_center=bg_clip.w/2, width=width)
            except Exception as e:
                logging.warning(f"⚠️ Ошибка фона, используем заливку: {e}")
                bg_clip = ColorClip(size=(width, height), color=(15, 23, 42), duration=total_dur)
        else:
            bg_clip = ColorClip(size=(width, height), color=(15, 23, 42), duration=total_dur)

        clips.append(bg_clip)
        font_to_use = FONT_PATH if os.path.exists(FONT_PATH) else None

        # 1. Хук
        try:
            hook_clip = TextClip(
                text=format_caption_text(hook_raw, 16), 
                font=font_to_use, font_size=28, color='black', 
                bg_color='#FACC15', size=(440, None), method='caption'
            ).with_position(('center', 260)).with_duration(dur_hook)
            clips.append(hook_clip)
        except Exception: pass

        # 2. Тезисы
        try:
            if body_list:
                sub_dur = dur_body / len(body_list)
                for idx, thesis in enumerate(body_list):
                    start_t = dur_hook + (idx * sub_dur)
                    thesis_clip = TextClip(
                        text=format_caption_text(f"🔥 {thesis}", 16), 
                        font=font_to_use, font_size=24, color='white', 
                        bg_color=(15, 23, 42), size=(440, None), method='caption'
                    ).with_position(('center', 440)).with_start(start_t).with_duration(sub_dur)
                    clips.append(thesis_clip)
        except Exception: pass

        # 3. CTA
        try:
            cta_clip = TextClip(
                text=format_caption_text(cta_raw, 16), 
                font=font_to_use, font_size=26, color='black', 
                bg_color='#38BDF8', size=(440, None), method='caption'
            ).with_position(('center', 680)).with_start(dur_hook + dur_body).with_duration(dur_cta)
            clips.append(cta_clip)
        except Exception: pass

        final_video = CompositeVideoClip(clips).with_audio(audio_clip)
        
        # Принудительная сборка мусора перед генерацией видео
        gc.collect()
        
        final_video.write_videofile(
            output_video_path, fps=18, codec="libx264", 
            audio_codec="aac", threads=1, preset="ultrafast", logger=None
        )
    finally:
        try:
            if audio_clip: audio_clip.close()
            if final_video: final_video.close()
            if raw_bg: raw_bg.close()
            if bg_clip: bg_clip.close()
            for c in clips:
                try: c.close()
                except Exception: pass
        except Exception: pass
        gc.collect()

    return output_video_path

# ----------------------------------------------------------------------
# 7. ДОСТАВКА И ОСНОВНОЙ ПАЙПЛАЙН С BINDING LOCK
# ----------------------------------------------------------------------
def send_video_to_telegram(video_path: str, post_text: str, override_chat_id: int = None):
    if not BOT_TOKEN: return
    target_id = override_chat_id or (re.findall(r'-?\d+', str(ADMIN_CHAT_ID)) or [None])[0]
    if not target_id: return
    
    tg_api_base = f"https://api.telegram.org/bot{BOT_TOKEN}"
    try:
        with open(video_path, 'rb') as vf:
            requests.post(tg_api_base + "/sendVideo", data={'chat_id': target_id, 'caption': post_text[:1000]}, files={'video': vf}, timeout=120)
    except Exception as e:
        logging.error(f"❌ Ошибка отправки в Telegram: {e}")

async def process_viral_url_pipeline(video_url: str, chat_id: int = None, keyword: str = "АНАЛИЗ", lang: str = "ru"):
    async with RENDER_LOCK:
        ensure_unicode_font()
        logging.info(f"🎬 Старт обработки ролика [{lang.upper()}]: {video_url}")
        
        components = download_viral_video_components(video_url)
        transcript = components.get("transcript", "") or "Виральный тренд по ИИ-автоматизации бизнеса 2026."
        bg_video_path = components.get("video_path", "")

        script_data = generate_script_from_viral_reference(transcript, keyword=keyword, lang=lang)
        
        file_id = f"viral_{lang}_{keyword.lower()}_{random.randint(1000, 9999)}"
        audio_path = os.path.join(OUTPUT_DIR, f"{file_id}.mp3")
        video_path = os.path.join(OUTPUT_DIR, f"{file_id}.mp4")

        await generate_speech_audio(script_data.get("speech_text", script_data.get("hook")), audio_path, lang=lang)
        render_vertical_video(script_data, audio_path, video_path, custom_bg_path=bg_video_path)

        target_bot = BOT2_USERNAME if keyword.upper() in ["ТЕСТ", "CUSTDEV"] else BOT1_USERNAME
        deep_link = f"[suspicious link removed]{target_bot}?start={script_data.get('deep_link_tag')}"
        
        post_content = (
            f"🎬 ГОТОВАЯ ВИРАЛЬНАЯ АДАПТАЦИЯ [{lang.upper()}]\n\n"
            f"📌 ЗАГОЛОВОК: {script_data.get('title')}\n\n"
            f"📝 ТЕКСТ ПОСТА:\n{script_data.get('cta')}\n\n"
            f"🔗 DEEP LINK ССЫЛКА:\n{deep_link}\n\n"
            f"🏷 ХЭШТЕГИ:\n#AIAgents #Automation #{keyword} #ViralStyle"
        )
        send_video_to_telegram(video_path, post_content, override_chat_id=chat_id)

# ----------------------------------------------------------------------
# 8. TELEGRAM BOT LISTENER & SCANNER
# ----------------------------------------------------------------------
async def telegram_bot_listener():
    if not BOT_TOKEN: return
    offset = 0
    logging.info("🤖 Прослушиватель Telegram (/viral) запущен!")
    tg_api_base = f"https://api.telegram.org/bot{BOT_TOKEN}"
    supported_domains = ["instagram", "youtube", "tiktok", "pin.it", "vk.com", "[suspicious link removed]"]
    
    while True:
        try:
            res = requests.get(tg_api_base + "/getUpdates", params={"offset": offset, "timeout": 20}, timeout=25)
            if res.status_code == 200:
                for update in res.json().get("result", []):
                    offset = update["update_id"] + 1
                    message = update.get("message", {}) or update.get("channel_post", {})
                    text = message.get("text", "")
                    chat_id = message.get("chat", {}).get("id")
                    
                    if text and (text.startswith("/viral") or ("http" in text and any(d in text for d in supported_domains))):
                        urls = re.findall(r'https?://[^\s]+', text)
                        if urls:
                            asyncio.create_task(process_viral_url_pipeline(urls[0], chat_id=chat_id))
        except Exception:
            await asyncio.sleep(5)
        await asyncio.sleep(1)

async def auto_tg_channel_scout_loop():
    logging.info("🔎 Авто-сканер каналов запущен!")
    await asyncio.sleep(60)
    while True:
        try:
            for channel in VIRAL_TG_CHANNELS:
                res = requests.get(f"https://t.me/s/{channel}", timeout=10)
                if res.status_code == 200:
                    video_links = re.findall(r'https://t\.me/' + channel + r'/\d+', res.text)
                    if video_links:
                        await process_viral_url_pipeline(video_links[-1], keyword="АНАЛИЗ", lang="ru")
                        break
        except Exception: pass
        await asyncio.sleep(12 * 3600)

async def scheduled_loop():
    await asyncio.sleep(20)
    toggle = True
    while True:
        try:
            bg_dummy = os.path.join(BG_DIR, "default.mp4")
            if toggle:
                await process_viral_url_pipeline(bg_dummy, keyword="АНАЛИЗ", lang="ru")
            else:
                await process_viral_url_pipeline(bg_dummy, keyword="КАЛЬКУЛЯТОР", lang="kz")
            toggle = not toggle
        except Exception as e:
            logging.error(f"❌ Ошибка автовыпуска: {e}")
        await asyncio.sleep(6 * 3600)

async def main():
    logging.basicConfig(level=logging.INFO)
    logging.info("🚀 Видео-Фабрика v5.6 Ultra-Stable & Memory-Optimized запущена!")
    
    asyncio.create_task(telegram_bot_listener())
    asyncio.create_task(auto_tg_channel_scout_loop())
    await scheduled_loop()

if __name__ == "__main__":
    threading.Thread(target=run_health_check_server, daemon=True).start()
    asyncio.run(main())
