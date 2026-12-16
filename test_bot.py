"""python test_bot.py: sin Telegram ni Ollama, en una carpeta temporal."""

import json
import os
import tempfile
from datetime import timedelta
from types import SimpleNamespace as NS
from unittest.mock import MagicMock, patch

os.chdir(tempfile.mkdtemp())
os.environ.update(TELEGRAM_TOKEN="1:x", ADMIN_ID="1", TIMEZONE="Europe/Madrid")
with open("datos_pole_v2.json", "w") as f:  # datos de una versión anterior, junto al bot
    json.dump(
        {"sistema": {"fecha_actual": "", "mes_actual": "", "ganadores_hoy": []}, "usuarios": {}, "variables": {}}, f
    )
import bot as b  # noqa: E402

handlers = {}
tg = MagicMock()
tg.message_handler.side_effect = lambda **kw: lambda fn: handlers.setdefault(fn.__name__, fn)
with patch.object(b.telebot, "TeleBot", return_value=tg), patch.object(b.ollama, "list"):
    b.main()


def say(text, uid, name):
    handlers["handle_all"](
        NS(text=text, chat=NS(id=5, type="group"), from_user=NS(id=uid, first_name=name, is_bot=False))
    )
    return tg.send_message.call_args


def data():
    with open("data/datos_pole_v2.json", encoding="utf-8") as f:
        return json.load(f)


assert os.path.exists("data/datos_pole_v2.json") and not os.path.exists("datos_pole_v2.json")


def chat(**kw):  # alguien hace la pole mientras la IA escribe
    say("pole", 10, "Ana_<b>")
    return {"message": {"content": "x" * 5000}}


with patch.object(b.ollama, "chat", side_effect=chat) as ia:
    sent = say("!resumen", 20, "Luis").args[1]
    assert len(sent) == 4096
    assert data()["usuarios"]["10"]["puntos"] >= 3, "el resumen no puede borrar la pole"
    assert "Paciencia" in say("!resumen", 20, "Luis").args[1] and ia.call_count == 1

assert "Ana_&lt;b&gt;" in say("otra pole", 10, "Ana_<b>").args[1]  # un nombre raro no rompe el mensaje
assert say("pole", 20, "Luis").kwargs["parse_mode"] == "HTML"
handlers["cmd_ranking"](NS(chat=NS(id=5)))
assert "<b>Ana_&lt;b&gt;</b>" in tg.send_message.call_args.args[1]

gifs = b.GifManager("data/gifs.json")
assert gifs.add_gif("gato", "1") and not gifs.add_gif("gato", "1") and gifs.load() == {"gato": ["1"]}

with open("data/gifs.json", "w") as f:
    f.write("{")
assert gifs.load() == {} and os.path.exists("data/gifs.json.roto")  # dañado: se aparta, no se pisa

h = b.HistoryManager("data/h.json", retention_hours=3)
now = b.PoleService(None, "Europe/Madrid")._get_now()
h.add_message(1, "a", "viejo", now - timedelta(hours=4))
h.add_message(1, "a", "nuevo", now)
assert h.get_recent_text(1) == "a: nuevo"
print("ok")
