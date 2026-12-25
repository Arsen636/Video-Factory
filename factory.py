import os
import json
import logging
import asyncio
import requests
import random
import time
import re
import threading
from http.server import HTTPServer, BaseHTTPRequestHandler

# Нейро-озвучка Edge-TTS и резервный gTTS
import edge_tts
from gtts import gTTS

try:
    from moviepy import ColorClip, CompositeVideoClip, TextClip, AudioFileClip
    MOVIEPY_AVAILABLE = True
except Exception as e:
    MOVIEPY_AVAILABLE = False

# ----------------------------------------------------------------------
# 1. НАСТРОЙКИ И ШРИФТЫ
# ----------------------------------------------------------------------
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
MODEL_NAME = "qwen/qwen3.8-27b"

BOT1_USERNAME = os.getenv("BOT1_USERNAME", "market_analyst_1_bot")
BOT2_USERNAME = os.getenv("BOT2_USERNAME", "Custdev_research_bot")
BOT_TOKEN = os.getenv("BOT_TOKEN", "")
ADMIN_CHAT_ID = os.getenv("ADMIN_CHAT_ID", "")

OUTPUT_DIR = os.path.join(os.getcwd(), "rendered_videos")
os.makedirs(OUTPUT_DIR, exist_ok=True)

# Определение локального шрифта
FONT_PATH = os.path.join(os.getcwd(), "DejaVuSans-Bold.ttf")
RAW_FONT_URL = "[suspicious link removed]"

def ensure_unicode_font():
    if not os.path.exists(FONT_PATH):
        try:
            logging.info("📥 Скачиваем шрифт DejaVuSans (RU/KZ)...")
            r = requests.get(RAW_FONT_URL, timeout=20)
            if r.status_code == 200:
                with open(FONT_PATH, "wb") as f:
                    f.write(r.content)
                logging.info("✅ Шрифт успешно загружен!")
            else:
                logging.warning(f"⚠️ Ошибка загрузки шрифта: {r.status_code}")
        except Exception as e:
            logging.warning(f"⚠️ Ошибка скачивания шрифта: {e}")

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
# 3. ТРЕНД-СКАНЕР И ИИ-ГЕНЕРАТОР
# ----------------------------------------------------------------------
def fetch_top_trending_topic(niche_keyword="ИИ бизнес автоматизация") -> str:
    fallback_trends = [
        "Как ИИ-агенты заменяют отдел продаж в 2026 году",
        "Автоматизация клиентского сервиса через ИИ-ботов",
        "Экономия 95% бюджета на маркетинге с помощью ИИ",
        "Как за 2 минуты проверить спрос на стартап без кода"
    ]
    try:
        from pytrends.request import TrendReq
        pytrend = TrendReq(hl='ru-RU', tz=360, timeout=(5, 10))
        suggestions = pytrend.suggestions(keyword=niche_keyword)
        if suggestions and isinstance(suggestions, list) and len(suggestions) > 0:
            top_item = suggestions[0]
            if isinstance(top_item, dict) and 'title' in top_item:
                return f"{top_item['title']} в бизнесе"
    except Exception as e:
        logging.warning(f"Trend Scout Notice: {e}")
    
    return random.choice(fallback_trends)

PROMPT_SCRIPT_GENERATOR = """
Ты — эксперт по виральным коротким видео (Reels / Shorts / TikTok).
На основе темы: "{TOPIC}"
Создай 15-секундный сценарий на языке: {LANG_NAME}.

ВЫДАЙ СТРОГО JSON БЕЗ ЛИШНЕГО ТЕКСТА И БЕЗ МАРКДАУН-РАЗМЕТКИ:
{{
  "trend_topic": "{TOPIC}",
  "title": "Заголовок видео",
  "hook": "Цепляющий хук (первые 3 сек)",
  "body": ["Тезис 1", "Тезис 2", "Тезис 3"],
  "cta": "Призыв к действию с кодовым словом {KEYWORD}",
  "speech_text": "Полный слитный текст для диктора на 12-15 секунд без специальных символов.",
  "keyword": "{KEYWORD}",
  "deep_link_tag": "reels_{KEYWORD_LOWER}_v2"
}}
"""

def generate_viral_script(keyword="АНАЛИЗ", lang="ru", custom_topic=None) -> dict:
    topic = custom_topic if custom_topic else fetch_top_trending_topic()
    clean_key = GROQ_API_KEY.strip()
    lang_name = "РУССКИЙ" if lang == "ru" else "КАЗАХСКИЙ"

    if lang == "kz":
        fallback_script = {
            "trend_topic": topic,
            "title": "ИИ-Автоматтандыру 2026",
            "hook": f"Бизнесте {topic.lower()} қалай қолдануға болады!",
            "body": ["1. Клиенттерге 24/7 жауап беру", "2. Авто-квалификациялау", "3. CRM-мен интеграция"],
            "cta": f"Тегін талдау үшін {keyword} сөзін жазыңыз!",
            "speech_text": f"2026 жылдың басты тренді бизнесті автоматтандыру және уақытты үнемдеу! Толық ақпарат пен тегін тест алу үшін қазір хабарламаға {keyword} сөзін жазыңыз!",
            "keyword": keyword,
            "deep_link_tag": f"reels_{keyword.lower()}_v2"
        }
    else:
        fallback_script = {
            "trend_topic": topic,
            "title": "ИИ-Автоматизация 2026",
            "hook": f"Вот как {topic.lower()} экономит $1,000 в месяц!",
            "body": ["1. Ответ клиентам 24/7", "2. Авто-квалификация лидов", "3. Синхронизация с CRM"],
            "cta": f"Напиши слово {keyword} для бесплатного разбора!",
            "speech_text": f"Вот как {topic.lower()} экономит тысячу долларов в месяц! Ответ клиентам 24 на 7, автоматическая квалификация лидов и полная интеграция с вашей CRM. Напишите слово {keyword} в сообщения для бесплатного разбора!",
            "keyword": keyword,
            "deep_link_tag": f"reels_{keyword.lower()}_v2"
        }

    if not clean_key:
        return fallback_script

    prompt = PROMPT_SCRIPT_GENERATOR.format(
        TOPIC=topic, 
        KEYWORD=keyword, 
        KEYWORD_LOWER=keyword.lower(), 
        LANG_NAME=lang_name
    )
    headers = {"Authorization": f"Bearer {clean_key}", "Content-Type": "application/json"}
    payload = {
        "model": MODEL_NAME,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.6,
        "max_tokens": 1000
    }
    try:
        res = requests.post(GROQ_URL, json=payload, headers=headers, timeout=30)
        if res.status_code == 200:
            content = res.json()["choices"]["message"]["content"]
            content = content.replace("```json", "").replace("```", "").strip()
            return json.loads(content)
    except Exception as e:
        logging.error(f"Ошибка генерации сценария: {e}")

    return fallback_script

# ----------------------------------------------------------------------
# 4. НАДЕЖНАЯ ОЗВУЧКА
# ----------------------------------------------------------------------
async def generate_speech_audio(text: str, output_audio_path: str, lang="ru"):
    voice_list = {
        "ru": ["ru-RU-DmitryNeural", "ru-RU-SvetlanaNeural"],
        "kz": ["kk-KZ-DauletNeural", "kk-KZ-AigulNeural"]
    }
    selected_voices = voice_list.get(lang, voice_list["ru"])
    
    for voice in selected_voices:
        try:
            communicate = edge_tts.Communicate(text, voice)
            await communicate.save(output_audio_path)
            if os.path.exists(output_audio_path) and os.path.getsize(output_audio_path) > 0:
                logging.info(f"✅ Озвучка Edge-TTS ({voice}) успешна!")
                return
        except Exception as e:
            logging.warning(f"⚠️ Сбой Edge-TTS ({voice}): {e}. Переход на запасной вариант...")
            await asyncio.sleep(1)

    try:
        logging.info("🔄 Переходим на диктор gTTS (Google)...")
        gtts_lang = "ru" if lang == "ru" else "kk"
        tts = gTTS(text=text, lang=gtts_lang)
        tts.save(output_audio_path)
        logging.info("✅ Озвучка gTTS успешно создана!")
    except Exception as e:
        logging.error(f"❌ Ошибка gTTS: {e}")
        raise e

# ----------------------------------------------------------------------
# 5. ВИРАЛЬНЫЙ СТИЛИЗОВАННЫЙ МОНТАЖ (REELS/SHORTS STYLE)
# ----------------------------------------------------------------------
def render_vertical_video(script_data: dict, audio_file: str, output_video_path: str) -> str:
    if not MOVIEPY_AVAILABLE:
        logging.error("MoviePy недоступен!")
        return ""

    width, height = 540, 960
    audio_clip = AudioFileClip(audio_file)
    duration = audio_clip.duration + 0.5

    # Динамический тёмно-синий фон
    bg_clip = ColorClip(size=(width, height), color=(15, 23, 42), duration=duration)
    clips = [bg_clip]

    font_to_use = FONT_PATH if os.path.exists(FONT_PATH) else None

    # 1. ХУК (0 - 4 сек): Желтая плашка + Черный жирный текст
    try:
        hook_text = script_data.get("hook", "Виральный ИИ-Инструмент")
        hook_clip = TextClip(
            text=f" {hook_text} ", 
            font=font_to_use, 
            font_size=28, 
            color='black', 
            bg_color='yellow', 
            size=(480, None), 
            method='caption'
        ).with_position(('center', 160)).with_duration(4.0)
        clips.append(hook_clip)
    except Exception as e:
        logging.error(f"Ошибка плашки 1: {e}")

    # 2. ТЕЗИСЫ (4 - 9 сек): Белый текст на тёмно-серой плашке
    try:
        body_list = script_data.get("body", [])
        body_text = "\n\n".join([f"• {item}" for item in body_list])
        body_clip = TextClip(
            text=f" {body_text} ", 
            font=font_to_use, 
            font_size=22, 
            color='white', 
            bg_color=(30, 41, 59), 
            size=(460, None), 
            method='caption'
        ).with_position(('center', 380)).with_start(4.0).with_duration(5.0)
        clips.append(body_clip)
    except Exception as e:
        logging.error(f"Ошибка плашки 2: {e}")

    # 3. CTA (9 сек - Конец): Неоново-бирюзовая плашка + Черный текст
    try:
        cta_text = script_data.get("cta", "Напиши кодовое слово")
        cta_clip = TextClip(
            text=f" {cta_text} ", 
            font=font_to_use, 
            font_size=26, 
            color='black', 
            bg_color='cyan', 
            size=(480, None), 
            method='caption'
        ).with_position(('center', 620)).with_start(9.0).with_duration(duration - 9.0)
        clips.append(cta_clip)
    except Exception as e:
        logging.error(f"Ошибка плашки 3: {e}")

    # 4. АНИМИРОВАННЫЙ ПРОГРЕСС-БАР УДЕРЖАНИЯ ВНИМАНИЯ
    try:
        progress_bar = ColorClip(size=(width, 8), color=(56, 189, 248), duration=duration).with_position(('left', 'bottom'))
        clips.append(progress_bar)
    except Exception: pass

    final_video = CompositeVideoClip(clips).with_audio(audio_clip)
    final_video.write_videofile(output_video_path, fps=24, codec="libx264", audio_codec="aac", logger=None)
    
    audio_clip.close()
    return output_video_path

# ----------------------------------------------------------------------
# 6. НАДЕЖНАЯ ОТПРАВКА В TELEGRAM
# ----------------------------------------------------------------------
def send_video_to_telegram(video_path: str, post_text: str):
    if not BOT_TOKEN or not ADMIN_CHAT_ID:
        logging.warning("⚠️ BOT_TOKEN или ADMIN_CHAT_ID не заданы.")
        return

    digits_list = re.findall(r'\d+', str(ADMIN_CHAT_ID))
    if not digits_list: 
        logging.error("❌ ADMIN_CHAT_ID не содержит цифр!")
        return
    
    chat_id = int("".join(digits_list))
    url_video = f"https://api.telegram.org/bot{BOT_TOKEN}/sendVideo"
    
    try:
        logging.info(f"📤 Отправляем готовое видео в Telegram (ID: {chat_id})...")
        with open(video_path, 'rb') as vf:
            files = {'video': vf}
            payload = {'chat_id': chat_id}
            
            if len(post_text) <= 1000:
                payload['caption'] = post_text
                
            res = requests.post(url_video, data=payload, files=files, timeout=120)
            if res.status_code == 200:
                logging.info("🚀 Видео успешно доставлено в Telegram!")
            else:
                logging.error(f"❌ Ошибка отправки видео: {res.status_code} {res.text}")
                
        if len(post_text) > 1000:
            url_msg = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
            requests.post(url_msg, json={"chat_id": chat_id, "text": post_text}, timeout=30)
            
    except Exception as e:
        logging.error(f"❌ Ошибка сети при отправке в Telegram: {e}")

# ----------------------------------------------------------------------
# 7. ОСНОВНОЙ ЦИКЛ
# ----------------------------------------------------------------------
async def run_factory_pipeline(keyword="АНАЛИЗ", lang="ru"):
    ensure_unicode_font()
    logging.info(f"\n🚀 Генерация роликов [{lang.upper()}] | Кодовое слово: {keyword}")
    
    script_data = generate_viral_script(keyword=keyword, lang=lang)
    file_id = f"video_{lang}_{keyword.lower()}_{random.randint(1000, 9999)}"
    
    audio_path = os.path.join(OUTPUT_DIR, f"{file_id}.mp3")
    video_path = os.path.join(OUTPUT_DIR, f"{file_id}.mp4")

    speech_text = script_data.get("speech_text", script_data.get("hook"))
    await generate_speech_audio(speech_text, audio_path, lang=lang)
    render_vertical_video(script_data, audio_path, video_path)

    target_bot = BOT2_USERNAME if keyword.upper() in ["ТЕСТ", "CUSTDEV"] else BOT1_USERNAME
    deep_link = f"https://t.me/{target_bot}?start={script_data.get('deep_link_tag')}"
    
    post_content = (
        f"🎬 НОВЫЙ РОЛИК ДЛЯ СОЦСЕТЕЙ [{lang.upper()}]\n\n"
        f"📌 ЗАГОЛОВОК: {script_data.get('title')}\n\n"
        f"📝 ТЕКСТ ПОСТА:\n{script_data.get('cta')}\n\n"
        f"🔗 DEEP LINK ССЫЛКА:\n{deep_link}\n\n"
        f"🏷 ХЭШТЕГИ:\n#AIAgents #Automation #{keyword} #NeuroBiz #Startups"
    )

    send_video_to_telegram(video_path, post_content)

async def scheduled_loop():
    while True:
        try:
            logging.info("🎬 Запуск автовыпуска контента...")
            await run_factory_pipeline(keyword="АНАЛИЗ", lang="ru")
            await asyncio.sleep(5)
            await run_factory_pipeline(keyword="КАЛЬКУЛЯТОР", lang="kz")
            logging.info("🎉 Выпуск завершен!")
        except Exception as e:
            logging.error(f"❌ Ошибка цикла: {e}")
            
        interval_hours = 12
        logging.info(f"💤 Ожидание перед следующим запуском ({interval_hours} ч)...")
        await asyncio.sleep(interval_hours * 3600)

async def main():
    logging.basicConfig(level=logging.INFO)
    logging.info("🚀 Авто-Фабрика видеороликов v2.0 запущена!")
    await scheduled_loop()

if __name__ == "__main__":
    threading.Thread(target=run_health_check_server, daemon=True).start()
    asyncio.run(main())
