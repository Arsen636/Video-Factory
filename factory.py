import os
import json
import logging
import asyncio
import requests
import random
from pytrends.request import TrendReq

# Нейро-озвучка Edge-TTS
import edge_tts

try:
    from moviepy import ColorClip, CompositeVideoClip, TextClip, AudioFileClip
    MOVIEPY_AVAILABLE = True
except Exception as e:
    MOVIEPY_AVAILABLE = False

# ----------------------------------------------------------------------
# 1. НАСТРОЙКИ И ПЕРЕМЕННЫЕ
# ----------------------------------------------------------------------
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
MODEL_NAME = "qwen/qwen3.8-27b"

BOT1_USERNAME = os.getenv("BOT1_USERNAME", "market_analyst_1_bot")
BOT2_USERNAME = os.getenv("BOT2_USERNAME", "Custdev_research_bot")

OUTPUT_DIR = os.path.join(os.getcwd(), "rendered_videos")
os.makedirs(OUTPUT_DIR, exist_ok=True)

VOICES = {
    "ru": "ru-RU-DmitryNeural",  # Мужской голос RU
    "kz": "kk-KZ-DauletNeural"   # Мужской голос KZ
}

# ----------------------------------------------------------------------
# 2. ТРЕНД-СКАНЕР (GOOGLE TRENDS + FALLBACK)
# ----------------------------------------------------------------------
def fetch_top_trending_topic(niche_keyword="ИИ бизнес автоматизация", geo="KZ") -> str:
    try:
        pytrend = TrendReq(hl='ru-RU', tz=360, timeout=(5, 10))
        suggestions = pytrend.suggestions(keyword=niche_keyword)
        if suggestions:
            return f"{suggestions[0].get('title', niche_keyword)} в бизнесе"
    except Exception as e:
        logging.warning(f"Trend Scout Warning: {e}")

    fallback_trends = [
        "Как ИИ-агенты заменяют отдел продаж в 2026 году",
        "Автоматизация клиентского сервиса через ИИ-ботов",
        "Экономия 95% бюджета на маркетинге с помощью ИИ",
        "Как за 2 минуты проверить спрос на стартап без кода"
    ]
    return random.choice(fallback_trends)

# ----------------------------------------------------------------------
# 3. ИИ-ГЕНЕРАТОР СЦЕНАРИЕВ
# ----------------------------------------------------------------------
PROMPT_SCRIPT_GENERATOR = """
Ты — эксперт по виральным коротким видео (Reels / Shorts / TikTok).
На основе темы: "{TOPIC}"
Создай 15-секундный сценарий на языке: {LANG_NAME}.

ВЫДАЙ СТРОГО JSON БЕЗ ЛИШНЕГО ТЕКСТА:
{{
  "trend_topic": "{TOPIC}",
  "title": "Заголовок видео",
  "hook": "Цепляющий хук (первые 3 сек)",
  "body": ["Тезис 1", "Тезис 2", "Тезис 3"],
  "cta": "Призыв к действию с кодовым словом {KEYWORD}",
  "speech_text": "Полный слитный текст для диктора, который будет озвучен за 12-15 секунд.",
  "keyword": "{KEYWORD}",
  "deep_link_tag": "reels_{KEYWORD_LOWER}_v2"
}}
"""

def generate_viral_script(keyword="АНАЛИЗ", lang="ru", custom_topic=None) -> dict:
    topic = custom_topic if custom_topic else fetch_top_trending_topic(geo="KZ")
    clean_key = GROQ_API_KEY.strip()
    lang_name = "РУССКИЙ" if lang == "ru" else "КАЗАХСКИЙ"

    if not clean_key:
        return {
            "trend_topic": topic,
            "title": "ИИ-Автоматизация 2026",
            "hook": f"Вот как {topic.lower()} экономит $1,000 в месяц!",
            "body": ["1. Ответ клиентам 24/7", "2. Авто-квалификация лидов", "3. Синхронизация с CRM"],
            "cta": f"Напиши слово {keyword} для бесплатного разбора!",
            "speech_text": f"Вот как {topic.lower()} экономит тысячу долларов в месяц! Ответ клиентам 24 на 7, автоматическая квалификация лидов и полная интеграция с вашей CRM. Напишите слово {keyword} в сообщения для бесплатного разбора!",
            "keyword": keyword,
            "deep_link_tag": f"reels_{keyword.lower()}_v2"
        }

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
            content = res.json()["choices"][0]["message"]["content"]
            content = content.replace("```json", "").replace("```", "").strip()
            return json.loads(content)
    except Exception as e:
        logging.error(f"Ошибка генерации сценария: {e}")

    return {
        "trend_topic": topic,
        "title": topic,
        "hook": f"Главный тренд: {topic}!",
        "body": ["1. Сканирование рынка", "2. Экономия 95% времени", "3. Бесплатный тест"],
        "cta": f"Напиши слово {keyword} в сообщения!",
        "speech_text": f"Главный тренд 2026 года: {topic}! Сканирование рынка, экономия времени и бесплатный тест. Напишите слово {keyword} в сообщения прямо сейчас!",
        "keyword": keyword,
        "deep_link_tag": f"reels_{keyword.lower()}_v2"
    }

# ----------------------------------------------------------------------
# 4. НЕЙРО-ОЗВУЧКА EDGE-TTS
# ----------------------------------------------------------------------
async def generate_speech_audio(text: str, output_audio_path: str, lang="ru"):
    voice = VOICES.get(lang, VOICES["ru"])
    communicate = edge_tts.Communicate(text, voice)
    await communicate.save(output_audio_path)

# ----------------------------------------------------------------------
# 5. МОНТАЖ 9:16 С АУДИО (MOVIEPY)
# ----------------------------------------------------------------------
def render_vertical_video(script_data: dict, audio_file: str, output_video_path: str) -> str:
    if not MOVIEPY_AVAILABLE:
        logging.error("MoviePy недоступен!")
        return ""

    width, height = 540, 960
    audio_clip = AudioFileClip(audio_file)
    duration = audio_clip.duration + 0.5

    bg_clip = ColorClip(size=(width, height), color=(15, 23, 42), duration=duration)
    clips = [bg_clip]

    # Плашка 1: Хук (0 - 4 сек)
    try:
        hook_text = script_data.get("hook", "Виральный ИИ-Инструмент")
        hook_clip = TextClip(text=hook_text, font_size=30, color='yellow', size=(480, None), method='caption').with_position(('center', 180)).with_duration(4.0)
        clips.append(hook_clip)
    except Exception: pass

    # Плашка 2: Тезисы (4 - 9 сек)
    try:
        body_list = script_data.get("body", [])
        body_text = "\n\n".join([f"• {item}" for item in body_list])
        body_clip = TextClip(text=body_text, font_size=24, color='white', size=(460, None), method='caption').with_position(('center', 380)).with_start(4.0).with_duration(5.0)
        clips.append(body_clip)
    except Exception: pass

    # Плашка 3: CTA (9 сек - Конец)
    try:
        cta_text = script_data.get("cta", "Напиши кодовое слово")
        cta_clip = TextClip(text=cta_text, font_size=28, color='cyan', size=(480, None), method='caption').with_position(('center', 550)).with_start(9.0).with_duration(duration - 9.0)
        clips.append(cta_clip)
    except Exception: pass

    final_video = CompositeVideoClip(clips).with_audio(audio_clip)
    final_video.write_videofile(output_video_path, fps=24, codec="libx264", audio_codec="aac", logger=None)
    
    audio_clip.close()
    return output_video_path

# ----------------------------------------------------------------------
# 6. ПОЛНЫЙ ЦИКЛ ГЕНЕРАЦИИ В ЛОКАЛЬНУЮ ПАПКУ
# ----------------------------------------------------------------------
async def run_factory_pipeline(keyword="АНАЛИЗ", lang="ru"):
    print(f"\n🚀 Запуск Фабрики Видео [{lang.upper()}] | Кодовое слово: {keyword}")
    
    # 1. Генерация текста
    script_data = generate_viral_script(keyword=keyword, lang=lang)
    file_id = f"video_{lang}_{keyword.lower()}_{random.randint(1000, 9999)}"
    
    audio_path = os.path.join(OUTPUT_DIR, f"{file_id}.mp3")
    video_path = os.path.join(OUTPUT_DIR, f"{file_id}.mp4")
    meta_path = os.path.join(OUTPUT_DIR, f"{file_id}.txt")

    # 2. Нейро-озвучка
    print("🎙 Озвучиваем диктором Edge-TTS...")
    speech_text = script_data.get("speech_text", script_data.get("hook"))
    await generate_speech_audio(speech_text, audio_path, lang=lang)

    # 3. Монтаж 9:16
    print("🎬 Монтируем вертикальное видео 9:16...")
    render_vertical_video(script_data, audio_path, video_path)

    # 4. Создание описательного файла
    target_bot = BOT2_USERNAME if keyword.upper() in ["ТЕСТ", "CUSTDEV"] else BOT1_USERNAME
    deep_link = f"https://t.me/{target_bot}?start={script_data.get('deep_link_tag')}"
    
    post_content = (
        f"📌 ЗАГОЛОВОК: {script_data.get('title')}\n\n"
        f"📝 ТЕКСТ ПОСТА:\n{script_data.get('cta')}\n\n"
        f"🔗 DEEP LINK ССЫЛКА:\n{deep_link}\n\n"
        f"🏷 ХЭШТЕГИ:\n#AIAgents #Automation #{keyword} #NeuroBiz #Startups"
    )
    
    with open(meta_path, "w", encoding="utf-8") as f:
        f.write(post_content)

    print(f"✅ УСПЕШНО СОХРАНЕНО В ПАПКУ: {OUTPUT_DIR}")
    print(f"📹 Видео: {video_path}")
    print(f"📄 Описание: {meta_path}\n")

if __name__ == "__main__":
    # Вызов генерации роликов на двух языках
    asyncio.run(run_factory_pipeline(keyword="АНАЛИЗ", lang="ru"))
    asyncio.run(run_factory_pipeline(keyword="КАЛЬКУЛЯТОР", lang="kz"))
