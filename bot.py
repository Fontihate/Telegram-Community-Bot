import html
import os
import json
import logging
import random
import re
import threading
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Any, TypedDict

import pytz
import requests
import telebot
from telebot import types
from dotenv import load_dotenv
import ollama

# --- 1. CARGA DE CONFIGURACIÓN ---
load_dotenv()

# Lo que hay que conservar va en estas carpetas: son los volúmenes de docker-compose.yml
DATA_DIR = "data"
LOG_DIR = "logs"
os.makedirs(DATA_DIR, exist_ok=True)
os.makedirs(LOG_DIR, exist_ok=True)

# --- 2. LOGGING PROFESIONAL ---
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    handlers=[logging.FileHandler(os.path.join(LOG_DIR, "bot_errors.log"), encoding="utf-8"), logging.StreamHandler()],
)
logger = logging.getLogger(__name__)


# --- 3. CONFIGURACIÓN Y CONSTANTES ---
class Config:
    TOKEN: str = os.getenv("TELEGRAM_TOKEN", "")
    OWM_KEY: str = os.getenv("OPENWEATHER_KEY", "")
    ADMIN_ID: int = int(os.getenv("ADMIN_ID", "0"))
    TIMEZONE: str = os.getenv("TIMEZONE", "Europe/Madrid")
    # Modelo de IA a usar (ej: llama3, mistral)
    OLLAMA_MODEL: str = os.getenv("OLLAMA_MODEL", "llama3")

    @classmethod
    def validate(cls):
        if not cls.TOKEN or cls.ADMIN_ID == 0:
            raise EnvironmentError("Faltan variables de entorno críticas")


# --- 4. MODELOS DE DATOS ---
class UserData(TypedDict):
    nombre: str
    puntos: int
    racha: int
    logros: List[str]
    ultima_pole: str


class SystemData(TypedDict):
    fecha_actual: str
    mes_actual: str
    ganadores_hoy: List[str]
    # Para guardar cuándo fue el último resumen
    ultimo_resumen: Optional[str]


class PoleData(TypedDict):
    sistema: SystemData
    usuarios: Dict[str, UserData]
    variables: Dict[str, str]


# --- 5. GESTOR DE DATOS ---
DATA_LOCK = threading.RLock()  # telebot atiende cada mensaje en un hilo: leer y guardar van juntos


def data_path(name: str) -> str:
    """Ruta en data/. Trae el archivo si una versión anterior lo dejó junto al bot."""
    path = os.path.join(DATA_DIR, name)
    if os.path.exists(name) and not os.path.exists(path):
        os.replace(name, path)
    return path


def load_json(path: str, default: Any) -> Any:
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default
    except json.JSONDecodeError as e:  # se aparta: al guardar encima se perdería
        logger.error(f"{path} está dañado ({e}). Copia en {path}.roto")
        os.replace(path, f"{path}.roto")
        return default


def save_json(path: str, data: Any) -> None:
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=4, ensure_ascii=False)
    os.replace(tmp, path)


class DataManager:
    def __init__(self, filename: str):
        self.filename = filename

    def _default_structure(self) -> PoleData:
        return {
            "sistema": {
                "fecha_actual": "",
                "mes_actual": "",
                "ganadores_hoy": [],
                "ultimo_resumen": None,  # fecha ISO
            },
            "usuarios": {},
            "variables": {},
        }

    def load(self) -> PoleData:
        data = load_json(self.filename, None) or self._default_structure()
        data["sistema"].setdefault("ultimo_resumen", None)
        return data

    def save(self, data: PoleData) -> None:
        save_json(self.filename, data)


# --- GESTOR DE HISTORIAL (MEMORIA A CORTO PLAZO) ---
class HistoryManager:
    """
    Guarda mensajes en un JSON separado y limpia los antiguos automáticamente.
    """

    def __init__(self, filename: str, retention_hours: int = 3):
        self.filename = filename
        self.retention_seconds = retention_hours * 3600

    def add_message(self, chat_id: int, user_name: str, text: str, timestamp: datetime):
        cid_str = str(chat_id)
        cutoff = timestamp - timedelta(seconds=self.retention_seconds)
        with DATA_LOCK:
            data = load_json(self.filename, {})
            messages = data.get(cid_str, []) + [{"user": user_name, "text": text, "time": timestamp.isoformat()}]
            # Los mensajes viejos se borran antes de guardar
            data[cid_str] = [m for m in messages if datetime.fromisoformat(m["time"]) > cutoff]
            save_json(self.filename, data)

    def get_recent_text(self, chat_id: int, hours: int = 2) -> str:
        """Devuelve el texto formateado de las últimas X horas para la IA."""
        with DATA_LOCK:
            data = load_json(self.filename, {})
        cid_str = str(chat_id)
        if cid_str not in data:
            return "No ha habido conversación reciente."

        cutoff = datetime.now(pytz.timezone(Config.TIMEZONE)) - timedelta(hours=hours)

        lines = []
        for msg in data[cid_str]:
            msg_time = datetime.fromisoformat(msg["time"])
            if msg_time > cutoff:
                lines.append(f"{msg['user']}: {msg['text']}")

        return "\n".join(lines) if lines else "No hay mensajes suficientes."


# --- SERVICIO OLLAMA (IA LOCAL) ---
class OllamaService:
    def __init__(self, model: str):
        self.model = model
        # Verificar conexión al inicio
        try:
            ollama.list()
            logger.info(f"Ollama conectado. Modelo activo: {self.model}")
        except Exception as e:
            logger.warning(f"No se pudo conectar a Ollama: {e}. La función de resumen fallará.")

    def generate_summary(self, conversation_text: str) -> str:
        prompt = (
            "Eres un bot de Telegram simpático y sarcástico. Tu misión es resumir la siguiente conversación "
            "de un grupo de amigos en un párrafo breve, gracioso y con un toque de guasa. "
            "Usa emojis. Si la conversación está vacía o es aburrida, inventa una excusa graciosa.\n\n"
            f"CONVERSACIÓN:\n{conversation_text}\n\nRESUMEN GRACIOSO:"
        )

        try:
            response = ollama.chat(model=self.model, messages=[{"role": "user", "content": prompt}])
            return response["message"]["content"]
        except Exception as e:
            logger.error(f"Error generando resumen Ollama: {e}")
            return "🤖 Mi cerebro de IA ha fallado. A lo mejor los servidores están patata."


# --- SERVICIOS EXISTENTES (POLE, CLIMA, GIF) ---
class PoleService:
    TITLES = [
        (300, "Ilitri Supremo 👑"),
        (100, "Piloto de F1 🏎️"),
        (50, "Shurmano de Bronce 🥉"),
        (10, "Conductor Novel 🚗"),
        (0, "Dominguero 🛵"),
    ]

    def __init__(self, data_manager: DataManager, timezone: str):
        self.dm = data_manager
        self.tz = pytz.timezone(timezone)

    def _get_now(self) -> datetime:
        return datetime.now(self.tz)

    def _get_title(self, points: int) -> str:
        for threshold, title in self.TITLES:
            if points >= threshold:
                return title
        return "Dominguero 🛵"

    def _check_resets(self, data: PoleData, now: datetime) -> PoleData:
        fecha_hoy = now.strftime("%Y-%m-%d")
        mes_actual = now.strftime("%Y-%m")
        if data["sistema"]["mes_actual"] != mes_actual:
            for uid in data["usuarios"]:
                data["usuarios"][uid]["puntos"] = 0
                data["usuarios"][uid]["racha"] = 0
            data["sistema"]["mes_actual"] = mes_actual
        if data["sistema"]["fecha_actual"] != fecha_hoy:
            data["sistema"]["fecha_actual"] = fecha_hoy
            data["sistema"]["ganadores_hoy"] = []
        return data

    def attempt_pole(self, user_id: int, name: str) -> Dict[str, Any]:
        with DATA_LOCK:
            return self._attempt_pole(user_id, name)

    def start_summary(self, cooldown: timedelta) -> int:
        """Reserva el resumen. Devuelve los minutos que faltan, o 0 si se puede hacer ya."""
        with DATA_LOCK:
            data = self.dm.load()
            now = self._get_now()
            last = data["sistema"]["ultimo_resumen"]
            remaining = datetime.fromisoformat(last) + cooldown - now if last else timedelta(0)
            if remaining > timedelta(0):
                return int(remaining.total_seconds() // 60) + 1
            data["sistema"]["ultimo_resumen"] = now.isoformat()
            self.dm.save(data)
            return 0

    def _attempt_pole(self, user_id: int, name: str) -> Dict[str, Any]:
        now = self._get_now()
        data = self.dm.load()
        data = self._check_resets(data, now)
        uid_str = str(user_id)
        ganadores = data["sistema"]["ganadores_hoy"]
        response = {"success": False, "message": ""}
        if len(ganadores) >= 3:
            response["message"] = f"🐢 Llegas tarde, {html.escape(name)}."
            return response
        if uid_str in ganadores:
            response["message"] = f"⛔ {html.escape(name)}, ya tienes medalla hoy."
            return response
        puesto = len(ganadores) + 1
        puntos_base = {1: 3, 2: 2, 3: 1}.get(puesto, 0)
        if uid_str not in data["usuarios"]:
            data["usuarios"][uid_str] = {"nombre": name, "puntos": 0, "racha": 0, "logros": [], "ultima_pole": ""}
        user = data["usuarios"][uid_str]
        user["nombre"] = name
        bonus_precision = 2 if puesto == 1 and now.second < 2 else 0
        logro_msg = ""
        if bonus_precision and "Francotirador" not in user["logros"]:
            user["logros"].append("Francotirador")
            logro_msg = "\n🎯 ¡POLE MILIMÉTRICA! (+2 pts)"
        ayer = (now - timedelta(days=1)).strftime("%Y-%m-%d")
        bonus_racha = 0
        racha_msg = ""
        if user["ultima_pole"] == ayer:
            user["racha"] += 1
            if user["racha"] >= 3:
                bonus_racha = 1
                racha_msg = f"\n🔥 ¡Racha de {user['racha']} días! (+1 pt)"
        else:
            user["racha"] = 1
        user["ultima_pole"] = now.strftime("%Y-%m-%d")
        total = puntos_base + bonus_precision + bonus_racha
        user["puntos"] += total
        data["sistema"]["ganadores_hoy"].append(uid_str)
        self.dm.save(data)
        medalla = ["🥇", "🥈", "🥉"][puesto - 1]
        response["success"] = True
        response["message"] = f"{medalla} <b>{html.escape(name)}</b> suma +{total} pts.{logro_msg}{racha_msg}"
        return response

    def get_ranking(self) -> str:
        with DATA_LOCK:
            data = self._check_resets(self.dm.load(), self._get_now())  # si ha cambiado el mes, a cero
        sorted_users = sorted(data["usuarios"].values(), key=lambda x: x["puntos"], reverse=True)
        if not sorted_users:
            return "Sin datos aún."
        msg = "🏆 <b>CLASIFICACIÓN</b> 🏆\n\n"
        for i, u in enumerate(sorted_users[:10], 1):
            msg += f"{i}. <b>{html.escape(u['nombre'])}</b>: {u['puntos']} pts | {self._get_title(u['puntos'])}\n"
        return msg


class WeatherService:
    BASE_URL = "https://api.openweathermap.org/data/2.5/weather"

    def __init__(self, api_key: str):
        self.api_key = api_key
        self.session = requests.Session()
        retry_adapter = requests.adapters.HTTPAdapter(max_retries=3)
        self.session.mount("https://", retry_adapter)

    def get_weather(self, zip_code: str) -> str:
        if not self.api_key:
            return "❌ Clima no configurado."
        params = {"zip": f"{zip_code},es", "appid": self.api_key, "units": "metric", "lang": "es"}
        try:
            response = self.session.get(self.BASE_URL, params=params, timeout=5)
            response.raise_for_status()
            r = response.json()
            return f"🌤️ {r['name']}: {r['main']['temp']}ºC, {r['weather'][0]['description']}"
        except Exception:
            return "❌ Error obteniendo el clima."


class GifManager:
    def __init__(self, filename: str):
        self.filename = filename

    def load(self) -> Dict[str, List[str]]:
        with DATA_LOCK:
            return load_json(self.filename, {})

    def add_gif(self, category: str, file_id: str) -> bool:
        with DATA_LOCK:
            data = self.load()
            gifs = data.setdefault(category, [])
            if file_id in gifs:
                return False
            gifs.append(file_id)
            save_json(self.filename, data)
            return True


# --- CONTROLADOR PRINCIPAL (BOT) ---


def main():
    try:
        Config.validate()
    except EnvironmentError as e:
        logger.critical(e)
        return

    bot = telebot.TeleBot(Config.TOKEN)

    # Inicializar Servicios
    pole_dm = DataManager(data_path("datos_pole_v2.json"))
    pole_service = PoleService(pole_dm, Config.TIMEZONE)
    weather_service = WeatherService(Config.OWM_KEY)
    gif_manager = GifManager(data_path("gifs_dinamicos.json"))

    # Inicializar Historial y Ollama
    history_manager = HistoryManager(data_path("historial.json"), retention_hours=3)
    ollama_service = OllamaService(Config.OLLAMA_MODEL)

    # --- Manejadores Admin ---
    def is_admin(message: types.Message):
        return message.from_user.id == Config.ADMIN_ID

    @bot.message_handler(content_types=["animation"], func=lambda m: m.chat.type == "private" and is_admin(m))
    def handle_admin_gif(message: types.Message):
        file_id = message.animation.file_id
        msg = bot.reply_to(message, "📥 <b>GIF detectado.</b>\n¿Categoría?", parse_mode="HTML")
        bot.register_next_step_handler(msg, process_gif_step, file_id)

    def process_gif_step(message: types.Message, file_id: str):
        if not message.text:
            return
        cat = message.text.strip().lower()
        if gif_manager.add_gif(cat, file_id):
            bot.send_message(message.chat.id, f"✅ Guardado en {cat}.")
        else:
            bot.send_message(message.chat.id, "⚠️ Ese GIF ya está en la categoría.")

    # --- Manejadores Comandos ---
    @bot.message_handler(commands=["ranking"])
    def cmd_ranking(message: types.Message):
        bot.send_message(message.chat.id, pole_service.get_ranking(), parse_mode="HTML")

    # --- Manejador Central ---
    @bot.message_handler(func=lambda m: True)
    def handle_all(message: types.Message):
        text = message.text
        if not text:
            return

        # FILTRO IMPORTANTE: Ignorar bots y canales
        if message.from_user.is_bot:
            return

        chat_id = message.chat.id
        user_name = message.from_user.first_name
        text_lower = text.lower()

        # Guardar mensaje en historial (solo si no es comando privado)
        if not text.startswith("/") and message.chat.type != "private":
            history_manager.add_message(chat_id, user_name, text, datetime.now(pytz.timezone(Config.TIMEZONE)))

        # --- COMANDO RESUMEN ---
        if text_lower == "!resumen":
            # 1. Cooldown: se reserva antes de generar, para que no se pidan dos a la vez
            minutes = pole_service.start_summary(timedelta(hours=2))
            if minutes:
                bot.send_message(chat_id, f"⏳ ¡Paciencia! El resumen está recargando. Quedan unos {minutes} minutos.")
                return

            # 2. Ejecutar Resumen
            bot.send_message(chat_id, "🧠 Procesando memoria de grupo... (esto puede tardar unos segundos)")

            history_text = history_manager.get_recent_text(chat_id, hours=2)
            summary = ollama_service.generate_summary(history_text)

            # 4096 caracteres es el máximo de Telegram
            bot.send_message(chat_id, f"📝 RESUMEN DE LA SITUACIÓN:\n\n{summary}"[:4096])
            return

        # --- Lógica estándar ---
        if text_lower.startswith("!tiempo"):
            try:
                cp = text.split()[1]
                bot.send_message(chat_id, weather_service.get_weather(cp))
            except Exception:
                bot.send_message(chat_id, "Uso: !tiempo <cp>")
            return

        if "hola china" in text_lower:
            hora = datetime.now(pytz.timezone("Asia/Shanghai")).strftime("%H:%M")
            bot.send_message(chat_id, f"🇨🇳 Hora en China: {hora}")
            return

        # POLE (Regex)
        if re.search(r"\bpole\b", text_lower):
            result = pole_service.attempt_pole(message.from_user.id, message.from_user.first_name)
            bot.send_message(chat_id, result["message"], parse_mode="HTML")
            return

        # GIFS
        gifs = gif_manager.load()
        for keyword in sorted(gifs.keys(), key=len, reverse=True):
            if re.search(rf"\b{re.escape(keyword)}\b", text_lower):
                bot.send_animation(chat_id, random.choice(gifs[keyword]))
                return

    logger.info("🤖 BOT INICIADO (con IA y memoria)")
    bot.infinity_polling(timeout=10, long_polling_timeout=5)


if __name__ == "__main__":
    main()
