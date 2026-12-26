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

# Парсер видео, аудио и субтитров
import yt_dlp

# Озвучка Edge-TTS и резервный gTTS
import edge_tts
from gtts import gTTS

try:
    from moviepy import (
        ColorClip, CompositeVideoClip, TextClip, 
        AudioFileClip, VideoFileClip, concatenate_videoclips
    )
    MOVIEPY_AVAILABLE = True
except Exception as e:
    MOVIEPY_AVAILABLE = False

# ----------------------------------------------------------------------
# 1. НАСТРОЙКИ, КЛЮЧИ И ШРИФТЫ
# ----------------------------------------------------------------------
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
GROQ_URL = os.getenv("GROQ_URL", "https://api.groq.com/openai/v1/chat/completions")
MODEL_NAME = "qwen/qwen3.8-27b"

BOT1_USERNAME = os.getenv("BOT1_USERNAME", "market_analyst_1_bot")
BOT2_USERNAME = os.getenv("BOT2_USERNAME", "Custdev_research_bot")
BOT_TOKEN = os.getenv("BOT_TOKEN", "")
ADMIN_CHAT_ID = os.getenv("ADMIN_CHAT_ID", "")

# Переменные для обхода блокировок
PROXY_URL = os.getenv("PROXY_URL", "")
COOKIES_TEXT = os.getenv("YOUTUBE_COOKIES", "")

# Публичные Telegram-каналы для фонового сканирования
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
            logging.info("📥 Скачиваем шрифт DejaVuSans (RU/KZ)...")
            r = requests.get(FONT_DOWNLOAD_URL, timeout=20)
            if r.status_code == 200:
                with open(FONT_PATH, "wb") as f:
                    f.write(r.content)
                logging.info("✅ Шрифт успешно загружен!")
        except Exception as e:
            logging.warning(f"⚠️ Ошибка скачивания шрифта: {e}")

def fix_speech_phonetics(text: str) -> str:
    """Точная фонетика терминов и символов (исправление '24/7', 'CRM', 'лидов')"""
    clean_text = text.replace('\u0301', '')
    
    # Исправление числительных, слэшей и аббревиатур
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
    """Компактное форматирование текста с переносом слов"""
    lines = textwrap.wrap(text, width=max_width)
    return "\n".join(lines) + "\n "

# ----------------------------------------------------------------------
# 2. HEALTH-CHECK СЕРВЕР ДЛЯ RENDER
# ----------------------------------------------------------------------
class HealthCheckHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        resp = b"OK"
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(resp)))
        self.end_headers()
        self.wfile.write(resp)

    def do_HEAD(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", "2")
        self.end_headers()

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
# 3. МОДУЛЬ СКАЧИВАНИЯ (TELEGRAM DIRECT + COBALT API + YT-DLP FALLBACK)
# ----------------------------------------------------------------------
def download_tg_video_direct(post_url: str, output_path: str) -> bool:
    """Прямое выкачивание видео из постов Telegram (t.me/s/...)"""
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
                    logging.info("🚀 Видео из Telegram-поста успешно скачано напрямую!")
                    return True
    except Exception as e:
        logging.warning(f"⚠️ Ошибка прямого скачивания из TG: {e}")
    return False

def download_via_cobalt(video_url: str, output_path: str) -> bool:
    """Загрузка видеороликов через Cobalt API"""
    cobalt_instances = [
        "https://api.cobalt.tools/",
        "https://co.wuk.sh/api/json"
    ]
    headers = {"Accept": "application/json", "Content-Type": "application/json"}
    payload = {"url": video_url, "videoQuality": "720"}

    for api_endpoint in cobalt_instances:
        try:
            res = requests.post(api_endpoint, json=payload, headers=headers, timeout=12)
            if res.status_code == 200:
                data = res.json()
                download_link = data.get("url") or data.get("picker", [{}]).get("url")
                if download_link:
                    r_file = requests.get(download_link, stream=True, timeout=60)
                    if r_file.status_code == 200:
                        with open(output_path, "wb") as f:
                            for chunk in r_file.iter_content(chunk_size=8192):
                                f.write(chunk)
                        logging.info("🚀 Видео успешно скачано через Cobalt API!")
                        return True
        except Exception: pass
    return False

def download_viral_video_components(video_url: str) -> dict:
    """Универсальный сканер медиа-компонентов с поддержкой куки и универсальных форматов"""
    video_filename = f"viral_bg_{random.randint(1000, 9999)}.mp4"
    audio_filename = f"viral_audio_{random.randint(1000, 9999)}.mp3"
    
    video_path = os.path.join(BG_DIR, video_filename)
    audio_path = os.path.join(AUDIO_DIR, audio_filename)
    
    cookie_path = os.path.join(os.getcwd(), "cookies.txt")
    if COOKIES_TEXT:
        try:
            with open(cookie_path, "w", encoding="utf-8") as f:
                f.write(COOKIES_TEXT)
        except Exception: pass

    result_data = {"video_path": "", "audio_path": "", "transcript": "", "title": ""}

    # 1. Попытка скачивания из Telegram
    if "t.me/" in video_url:
        if download_tg_video_direct(video_url, video_path):
            result_data["video_path"] = video_path

    # 2. Попытка скачивания через Cobalt API
    if not result_data["video_path"] and video_url.startswith("http"):
        if download_via_cobalt(video_url, video_path):
            result_data["video_path"] = video_path

    # 3. МОДУЛЬ СКАЧИВАНИЯ (TELEGRAM DIRECT + COBALT API + YT-DLP FALLBACK)
# ----------------------------------------------------------------------
def download_tg_video_direct(post_url: str, output_path: str) -> bool:
    """Прямое выкачивание видео из постов Telegram (t.me/s/...)"""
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
                    logging.info("🚀 Видео из Telegram-поста успешно скачано напрямую!")
                    return True
    except Exception as e:
        logging.warning(f"⚠️ Ошибка прямого скачивания из TG: {e}")
    return False

def download_via_cobalt(video_url: str, output_path: str) -> bool:
    """Загрузка видеороликов через Cobalt API"""
    cobalt_instances = [
        "https://api.cobalt.tools/",
        "https://co.wuk.sh/api/json"
    ]
    headers = {"Accept": "application/json", "Content-Type": "application/json"}
    payload = {"url": video_url, "videoQuality": "720"}

    for api_endpoint in cobalt_instances:
        try:
            res = requests.post(api_endpoint, json=payload, headers=headers, timeout=12)
            if res.status_code == 200:
                data = res.json()
                download_link = data.get("url") or data.get("picker", [{}]).get("url")
                if download_link:
                    r_file = requests.get(download_link, stream=True, timeout=60)
                    if r_file.status_code == 200:
                        with open(output_path, "wb") as f:
                            for chunk in r_file.iter_content(chunk_size=8192):
                                f.write(chunk)
                        logging.info("🚀 Видео успешно скачано через Cobalt API!")
                        return True
        except Exception: pass
    return False

def download_viral_video_components(video_url: str) -> dict:
    """Универсальный сканер медиа-компонентов с поддержкой куки, субтитров и универсальных форматов"""
    video_filename = f"viral_bg_{random.randint(1000, 9999)}.mp4"
    audio_filename = f"viral_audio_{random.randint(1000, 9999)}.mp3"
    
    video_path = os.path.join(BG_DIR, video_filename)
    audio_path = os.path.join(AUDIO_DIR, audio_filename)
    
    cookie_path = os.path.join(os.getcwd(), "cookies.txt")
    if COOKIES_TEXT:
        try:
            with open(cookie_path, "w", encoding="utf-8") as f:
                f.write(COOKIES_TEXT)
        except Exception: pass

    result_data = {"video_path": "", "audio_path": "", "transcript": "", "title": ""}

    # 1. Попытка скачивания из Telegram
    if "t.me/" in video_url:
        if download_tg_video_direct(video_url, video_path):
            result_data["video_path"] = video_path

    # 2. Попытка скачивания через Cobalt API
    if not result_data["video_path"] and video_url.startswith("http"):
        if download_via_cobalt(video_url, video_path):
            result_data["video_path"] = video_path

    # 3. Резервный yt-dlp с гибким выбором форматов и полным извлечением субтитров
    if not result_data["video_path"]:
        target_target = video_url
        if "youtube" in video_url or not video_url.startswith("http"):
            target_target = "ytsearch3:ИИ агенты автоматизация бизнеса shorts"

        user_agents = [
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.2 Safari/605.1.15"
        ]
        
        ydl_opts = {
            'format': 'best[ext=mp4]/bestvideo+bestaudio/best',
            'outtmpl': video_path,
            'writesubtitles': True,
            'writeautomaticsub': True,
            'subtitleslangs': ['ru', 'en', 'kk'],
            'skip_download': False,
            'overwrites': True,
            'quiet': True,
            'no_warnings': True,
            'user_agent': random.choice(user_agents),
            'extractor_args': {'youtube': {'player_client': ['android', 'web']}}
        }
        
        if os.path.exists(cookie_path):
            ydl_opts['cookiefile'] = cookie_path

        if PROXY_URL:
            ydl_opts['proxy'] = PROXY_URL

        try:
            logging.info(f"📥 Запуск yt-dlp: {target_target}...")
            time.sleep(random.uniform(1.0, 2.0))
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(target_target, download=True)
                if info and 'entries' in info and len(info['entries']) > 0:
                    info = info['entries'][0]

                result_data["video_path"] = video_path
                if info and info.get('title'):
                    result_data["title"] = info['title']
                    result_data["transcript"] += info['title'] + ". "
                if info and info.get('description'):
                    result_data["transcript"] += info['description'] + " "
                    
                # Чтение и очистка файлов субтитров (.vtt / .srt)
                sub_files = [f for f in os.listdir(BG_DIR) if f.endswith(('.vtt', '.srt'))]
                for sub_f in sub_files:
                    sub_p = os.path.join(BG_DIR, sub_f)
                    try:
                        with open(sub_p, 'r', encoding='utf-8', errors='ignore') as sf:
                            raw_sub = sf.read()
                            lines = [
                                line.strip() for line in raw_sub.splitlines() 
                                if line.strip() 
                                and not line.startswith(('WEBVTT', 'NOTE', '00:', '01:', '02:')) 
                                and not line.isdigit() 
                                and '<' not in line
                            ]
                            result_data["transcript"] += " ".join(lines) + " "
                        os.remove(sub_p)
                    except Exception: pass
        except Exception as e:
            logging.error(f"❌ Ошибка yt-dlp: {e}")

    # 4. Извлечение звуковой дорожки
    try:
        if MOVIEPY_AVAILABLE and result_data["video_path"] and os.path.exists(result_data["video_path"]):
            clip = VideoFileClip(result_data["video_path"])
            if clip.audio:
                clip.audio.write_audiofile(audio_path, logger=None)
                result_data["audio_path"] = audio_path
            clip.close()
    except Exception as e:
        logging.warning(f"⚠️ Извлечение аудио пропущено: {e}")

    logging.info(f"✅ Извлечено символов текста: {len(result_data['transcript'])}")
    return result_data

# ----------------------------------------------------------------------
# 4. ИИ-РЕВЕРС-ИНЖИНИРИНГ СЦЕНАРИЕВ (GROQ QWEN 3.8)
# ----------------------------------------------------------------------
PROMPT_REVERSE_ENGINEER = """
Ты — топовый вирусолог Reels, Shorts и TikTok.
Перед тобой транскрипт и название УСПЕШНОГО ВИРАЛЬНОГО РОЛИКА:
"{VIRAL_TRANSCRIPT}"

ТВОЯ ЗАДАЧА:
1. Проведи реверс-инжиниринг: выдели 3 ключевых виральных компонента (Хук-триггер, подача проблемы, визуальный акцент).
2. На основе этой структуры создай 15-секундный ролик на языке {LANG_NAME}, полностью адаптированный под ИИ-автоматизацию бизнеса и наших Telegram-ботов.

ТРЕБОВАНИЯ К CTA:
Финальная фраза ("cta") и закадровый голос диктора ОБЯЗАТЕЛЬНО должны завершаться призывом:
"Переходи по ссылке на бота и напиши слово {KEYWORD}!"

ВЫДАЙ СТРОГО JSON БЕЗ ЛИШНЕГО ТЕКСТА:
{{
  "viral_pattern_analyzed": "Суть выигрышного хука и структуры",
  "trend_topic": "Реверс-инжиниринг",
  "title": "Заголовок адаптации",
  "hook": "Мощный хук (первые 3 сек)",
  "body": ["Тезис 1", "Тезис 2", "Тезис 3"],
  "cta": "Переходи по ссылке на бота и напиши слово {KEYWORD}!",
  "speech_text": "Полный текст диктора для озвучки на 12-15 секунд.",
  "keyword": "{KEYWORD}",
  "deep_link_tag": "reels_{KEYWORD_LOWER}_viral"
}}
"""

def generate_script_from_viral_reference(viral_transcript: str, keyword="АНАЛИЗ", lang="ru") -> dict:
    clean_key = GROQ_API_KEY.strip()
    lang_name = "РУССКИЙ" if lang == "ru" else "КАЗАХСКИЙ"

    fallback = {
        "viral_pattern_analyzed": "Парадокс + Цифровое доказательство",
        "trend_topic": "ИИ-Автоматизация 2026",
        "title": "Виральная ИИ-Схема 2026",
        "hook": "Вот как ИИ-агенты заменяют 90% рутины!",
        "body": ["Авто-квалификация клиентов", "Ответы 24 на 7 без задержек", "Синхронизация с Цэ-Эр-Эм"],
        "cta": f"Переходи по ссылке на бота и напиши слово {keyword}!",
        "speech_text": f"Вот как ИИ-агенты заменяют 90% рутины! Ответы клиентам 24 на 7 и авто-квалификация лидов. Переходи по ссылке на бота и напиши слово {keyword}!",
        "keyword": keyword,
        "deep_link_tag": f"reels_{keyword.lower()}_viral"
    }

    if not clean_key:
        return fallback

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
    try:
        res = requests.post(GROQ_URL, json=payload, headers=headers, timeout=30)
        if res.status_code == 200:
            content = res.json()["choices"][0]["message"]["content"]
            content = content.replace("```json", "").replace("```", "").strip()
            data = json.loads(content)
            if "speech_text" in data:
                data["speech_text"] = fix_speech_phonetics(data["speech_text"])
            return data
    except Exception as e:
        logging.error(f"❌ Ошибка Groq реверс-инжиниринга: {e}")

    return fallback

# ----------------------------------------------------------------------
# 5. СИНТЕЗ ОЗВУЧКИ (EDGE-TTS / GTTS)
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
# 6. ОПТИМИЗИРОВАННЫЙ МОНТАЖ (540x960 9:16, 18 FPS, RAM-SAFE)
# ----------------------------------------------------------------------
def render_vertical_video(script_data: dict, audio_file: str, output_video_path: str, custom_bg_path: str = None) -> str:
    if not MOVIEPY_AVAILABLE: return ""

    # Легкое разрешение 540x960 (экономия 50%+ ОЗУ)
    width, height = 540, 960
    audio_clip = AudioFileClip(audio_file)
    total_dur = audio_clip.duration + 0.3

    hook_raw = script_data.get("hook", "Виральный ИИ-Инструмент")
    body_list = script_data.get("body", ["Автоматизация бизнеса", "Рост конверсии", "Экономия времени"])
    cta_raw = script_data.get("cta", "Переходи по ссылке на бота!")

    len_h = max(len(hook_raw), 1)
    len_b = max(sum(len(t) for t in body_list), 1)
    len_c = max(len(cta_raw), 1)
    total_chars = len_h + len_b + len_c

    dur_hook = max(2.0, round(total_dur * (len_h / total_chars), 2))
    dur_body = max(3.0, round(total_dur * (len_b / total_chars), 2))
    dur_cta  = max(2.0, round(total_dur - dur_hook - dur_body, 2))

    bg_files = []
    if custom_bg_path and os.path.exists(custom_bg_path):
        bg_files = [custom_bg_path]
    else:
        bg_files = [os.path.join(BG_DIR, f) for f in os.listdir(BG_DIR) if f.endswith(('.mp4', '.mov'))]

    raw_bg, bg_clip = None, None

    if bg_files:
        try:
            chosen_bg = random.choice(bg_files)
            raw_bg = VideoFileClip(chosen_bg).without_audio()
            repeat_count = int(total_dur / raw_bg.duration) + 2
            looped_bg = concatenate_videoclips([raw_bg] * repeat_count)
            bg_clip = looped_bg.subclipped(0, total_dur).resized(height=height).cropped(x_center=looped_bg.w/2, width=width)
        except Exception:
            bg_clip = ColorClip(size=(width, height), color=(15, 23, 42), duration=total_dur)
    else:
        bg_clip = ColorClip(size=(width, height), color=(15, 23, 42), duration=total_dur)

    clips = [bg_clip]
    font_to_use = FONT_PATH if os.path.exists(FONT_PATH) else None

    # 1. ТИКТОК-СТАЙЛ ХУК (Смещение Y=260, ширинa 440px)
    try:
        hook_text = format_caption_text(hook_raw, max_width=16)
        hook_clip = TextClip(
            text=hook_text, 
            font=font_to_use, 
            font_size=28, 
            color='black', 
            bg_color='#FACC15', 
            size=(440, None), 
            method='caption'
        ).with_position(('center', 260)).with_duration(dur_hook)
        clips.append(hook_clip)
    except Exception as e: logging.error(f"Ошибка плашки 1: {e}")

    # 2. ДИНАМИЧЕСКИЕ ПООЧЕРЕДНЫЕ ТЕЗИСЫ
    try:
        if body_list:
            sub_dur = dur_body / len(body_list)
            for idx, thesis in enumerate(body_list):
                start_t = dur_hook + (idx * sub_dur)
                thesis_text = format_caption_text(f"🔥 {thesis}", max_width=16)
                thesis_clip = TextClip(
                    text=thesis_text, 
                    font=font_to_use, 
                    font_size=24, 
                    color='white', 
                    bg_color=(15, 23, 42), 
                    size=(440, None), 
                    method='caption'
                ).with_position(('center', 440)).with_start(start_t).with_duration(sub_dur)
                clips.append(thesis_clip)
    except Exception as e: logging.error(f"Ошибка тезисов: {e}")

    # 3. СВЕТЯЩИЙСЯ CTA (Неоново-голубая плашка)
    try:
        cta_text = format_caption_text(cta_raw, max_width=16)
        cta_clip = TextClip(
            text=cta_text, 
            font=font_to_use, 
            font_size=26, 
            color='black', 
            bg_color='#38BDF8', 
            size=(440, None), 
            method='caption'
        ).with_position(('center', 680)).with_start(dur_hook + dur_body).with_duration(dur_cta)
        clips.append(cta_clip)
    except Exception as e: logging.error(f"Ошибка плашки 3: {e}")

    # 4. Прогресс-бар
    try:
        progress_bar = ColorClip(size=(width, 10), color=(56, 189, 248), duration=total_dur).with_position(('left', 'bottom'))
        clips.append(progress_bar)
    except Exception: pass

    final_video = CompositeVideoClip(clips).with_audio(audio_clip)
    
    final_video.write_videofile(
        output_video_path, 
        fps=18, 
        codec="libx264", 
        audio_codec="aac", 
        threads=1, 
        preset="ultrafast", 
        logger=None
    )
    
    try:
        audio_clip.close()
        final_video.close()
        if raw_bg: raw_bg.close()
        if bg_clip: bg_clip.close()
    except Exception: pass
    
    gc.collect()
    return output_video_path

# ----------------------------------------------------------------------
# 7. ДОСТАВКА В TELEGRAM
# ----------------------------------------------------------------------
def send_video_to_telegram(video_path: str, post_text: str, override_chat_id: int = None):
    if not BOT_TOKEN: return

    target_id = override_chat_id
    if not target_id:
        digits_list = re.findall(r'-?\d+', str(ADMIN_CHAT_ID))
        if not digits_list: return
        target_id = int(digits_list)
    
    tg_api_base = f"https://api.telegram.org/bot{BOT_TOKEN}"
    url_video = tg_api_base + "/sendVideo"
    
    try:
        logging.info(f"📤 Отправляем готовое видео в Telegram Chat (ID: {target_id})...")
        with open(video_path, 'rb') as vf:
            files = {'video': vf}
            payload = {'chat_id': target_id}
            if len(post_text) <= 1000:
                payload['caption'] = post_text
                
            res = requests.post(url_video, data=payload, files=files, timeout=120)
            if res.status_code == 200:
                logging.info("🚀 Видео успешно доставлено!")
            else:
                logging.error(f"❌ Ошибка отправки: {res.status_code} {res.text}")
                
        if len(post_text) > 1000:
            url_msg = tg_api_base + "/sendMessage"
            requests.post(url_msg, json={"chat_id": target_id, "text": post_text}, timeout=30)
            
    except Exception as e:
        logging.error(f"❌ Ошибка сети при отправке: {e}")

# ----------------------------------------------------------------------
# 8. ОСНОВНОЙ ПАЙПЛАЙН АДАПТАЦИИ РОЛИКОВ
# ----------------------------------------------------------------------
async def process_viral_url_pipeline(video_url: str, chat_id: int = None, keyword: str = "АНАЛИЗ", lang: str = "ru"):
    ensure_unicode_font()
    
    if chat_id and BOT_TOKEN:
        tg_api_base = f"https://api.telegram.org/bot{BOT_TOKEN}"
        url_msg = tg_api_base + "/sendMessage"
        requests.post(url_msg, json={
            "chat_id": chat_id, 
            "text": f"⏳ Ссылка принята! Скачиваю медиа-компоненты с {video_url} и запускаю ИИ-реверс-инжиниринг... (1–2 мин) 🚀"
        }, timeout=10)

    # 1. Загрузка компонентов
    components = download_viral_video_components(video_url)
    transcript = components.get("transcript", "")
    bg_video_path = components.get("video_path", "")
    
    if not transcript:
        transcript = f"Виральный тренд по ИИ-автоматизации бизнеса, экономии времени и росту продаж в 2026 году."

    # 2. ИИ-декомпозиция стиля
    script_data = generate_script_from_viral_reference(transcript, keyword=keyword, lang=lang)
    
    file_id = f"viral_adapt_{lang}_{keyword.lower()}_{random.randint(1000, 9999)}"
    audio_path = os.path.join(OUTPUT_DIR, f"{file_id}.mp3")
    video_path = os.path.join(OUTPUT_DIR, f"{file_id}.mp4")

    # 3. Синтез речи
    speech_text = script_data.get("speech_text", script_data.get("hook"))
    await generate_speech_audio(speech_text, audio_path, lang=lang)
    
    # 4. Легкий виральный монтаж (540x960 HD, 18 FPS)
    render_vertical_video(script_data, audio_path, video_path, custom_bg_path=bg_video_path)

    target_bot = BOT2_USERNAME if keyword.upper() in ["ТЕСТ", "CUSTDEV"] else BOT1_USERNAME
    deep_link = f"https://t.me/{target_bot}?start={script_data.get('deep_link_tag')}"
    
    pattern_info = f"💡 Скопированная виральная механика: {script_data.get('viral_pattern_analyzed', 'Адаптировано')}\n\n"

    post_content = (
        f"🎬 ГОТОВАЯ ВИРАЛЬНАЯ АДАПТАЦИЯ [{lang.upper()}]\n\n"
        f"{pattern_info}"
        f"📌 ЗАГОЛОВОК: {script_data.get('title')}\n\n"
        f"📝 ТЕКСТ ПОСТА:\n{script_data.get('cta')}\n\n"
        f"🔗 DEEP LINK ССЫЛКА:\n{deep_link}\n\n"
        f"🏷 ХЭШТЕГИ:\n#AIAgents #Automation #{keyword} #ViralStyle #Reels2026"
    )

    # 5. Доставка ролика в чат или группу
    send_video_to_telegram(video_path, post_content, override_chat_id=chat_id)

# ----------------------------------------------------------------------
# 9. TELEGRAM BOT LISTENER
# ----------------------------------------------------------------------
async def telegram_bot_listener():
    if not BOT_TOKEN: return
    offset = 0
    logging.info("🤖 Групповой и личный прослушиватель Telegram (/viral) запущен!")
    tg_api_base = f"https://api.telegram.org/bot{BOT_TOKEN}"
    supported_domains = ["instagram", "youtube", "tiktok", "pin.it", "vk.com", "t.me"]
    
    while True:
        try:
            url = tg_api_base + "/getUpdates"
            params = {"offset": offset, "timeout": 20}
            res = requests.get(url, params=params, timeout=25)
            if res.status_code == 200:
                data = res.json()
                for update in data.get("result", []):
                    offset = update["update_id"] + 1
                    message = update.get("message", {}) or update.get("channel_post", {})
                    text = message.get("text", "")
                    chat_id = message.get("chat", {}).get("id")
                    
                    if text and (text.startswith("/viral") or ("http" in text and any(d in text for d in supported_domains))):
                        urls = re.findall(r'https?://[^\s]+', text)
                        if urls:
                            target_url = urls[0]
                            logging.info(f"📩 Принята ссылка в чате ({chat_id}): {target_url}")
                            asyncio.create_task(process_viral_url_pipeline(target_url, chat_id=chat_id))
                        elif text.startswith("/viral"):
                            requests.post(tg_api_base + "/sendMessage", json={
                                "chat_id": chat_id,
                                "text": "⚠️ Укажите ссылку на ролик.",
                                "parse_mode": "Markdown"
                            })
        except Exception as e:
            logging.warning(f"⚠️ Ошибка прослушивателя: {e}")
            await asyncio.sleep(5)
        await asyncio.sleep(1)

# ----------------------------------------------------------------------
# 10. АВТО-ПАРСЕР TELEGRAM-КАНАЛОВ
# ----------------------------------------------------------------------
async def auto_tg_channel_scout_loop():
    logging.info("🔎 Авто-сканер виральных Telegram-каналов запущен!")
    while True:
        try:
            for channel in VIRAL_TG_CHANNELS:
                logging.info(f"🔎 Сканируем виральный канал @{channel}...")
                web_url = f"https://t.me/s/{channel}"
                res = requests.get(web_url, timeout=10)
                if res.status_code == 200:
                    video_links = re.findall(r'https://t\.me/' + channel + r'/\d+', res.text)
                    if video_links:
                        top_link = video_links[-1]
                        logging.info(f"🔥 Найден свежий тренд в @{channel}: {top_link}")
                        await process_viral_url_pipeline(top_link, keyword="АНАЛИЗ", lang="ru")
                        break
        except Exception as e:
            logging.warning(f"⚠️ Ошибка авто-сканера каналов: {e}")
            
        await asyncio.sleep(12 * 3600)

# ----------------------------------------------------------------------
# 11. РАСПИСАНИЕ И MAIN
# ----------------------------------------------------------------------
async def scheduled_loop():
    toggle = True
    while True:
        try:
            if toggle:
                logging.info("🎬 Запуск автовыпуска ролика на РУССКОМ языке...")
                await process_viral_url_pipeline(
                    video_url="ytsearch3:ИИ агенты автоматизация бизнеса shorts", 
                    keyword="АНАЛИЗ", 
                    lang="ru"
                )
            else:
                logging.info("🎬 Запуск автовыпуска ролика на КАЗАХСКОМ языке...")
                await process_viral_url_pipeline(
                    video_url="ytsearch3:ИИ автоматизация 2026 shorts", 
                    keyword="КАЛЬКУЛЯТОР", 
                    lang="kz"
                )
            
            toggle = not toggle
            logging.info("🎉 Автовыпуск завершен!")
        except Exception as e:
            logging.error(f"❌ Ошибка цикла автовыпуска: {e}")
            
        interval_hours = 6
        logging.info(f"💤 Пауза до следующего автовыпуска ({interval_hours} ч)...")
        await asyncio.sleep(interval_hours * 3600)

async def main():
    logging.basicConfig(level=logging.INFO)
    logging.info("🚀 Видео-Фабрика v5.2 Ultra-Light RAM запущена!")
    
    asyncio.create_task(telegram_bot_listener())
    asyncio.create_task(auto_tg_channel_scout_loop())
    await scheduled_loop()

if __name__ == "__main__":
    threading.Thread(target=run_health_check_server, daemon=True).start()
    asyncio.run(main())
