<div align="center">

# 🏁 Telegram Pole & IA Bot

![Python](https://img.shields.io/badge/Python-3776AB?style=for-the-badge&logo=python&logoColor=white) ![Telegram](https://img.shields.io/badge/Telegram-26A5E4?style=for-the-badge&logo=telegram&logoColor=white) ![Ollama](https://img.shields.io/badge/Ollama-000000?style=for-the-badge&logo=ollama&logoColor=white) ![Docker](https://img.shields.io/badge/Docker-2496ED?style=for-the-badge&logo=docker&logoColor=white)

[![test](https://github.com/Fontihate/Telegram-Community-Bot/actions/workflows/test.yml/badge.svg)](https://github.com/Fontihate/Telegram-Community-Bot/actions/workflows/test.yml)

</div>

Bot para animar grupos de Telegram: un juego diario por ver quién llega primero, resúmenes de la conversación con una IA que corre **en tu propio equipo**, GIFs por palabra clave y el tiempo.

> **English:** Telegram bot for group chats: a daily "first!" game with points, streaks and rankings, funny conversation summaries from a local LLM (Ollama), keyword GIFs and weather. Runs in Docker.

## ✨ Qué hace

| Escribes | Responde |
|---|---|
| `pole` en cualquier frase | Las tres primeras personas del día suman 3, 2 y 1 puntos, más los bonus de precisión y de racha |
| `/ranking` | Clasificación del mes, con títulos |
| `!resumen` | Resumen con guasa de las dos últimas horas (cada 2 h) |
| `!tiempo 28001` | El tiempo en ese código postal |
| `hola china` | La hora en China |
| una palabra guardada | Uno de sus GIFs |

Quien administra guarda los GIFs enviándoselos al bot por privado.

## 🧭 Cómo funciona

```mermaid
flowchart LR
    T([Grupo de Telegram]) --> B[Bot]
    B --> P[Juego de la pole] --> D[(data/*.json)]
    B --> H[Historial de 3 h] --> D
    B -- !resumen --> O[Ollama, en local]
    H -.-> O
    B -- !tiempo --> W[OpenWeather]
```

## 🚀 Instalar

Necesitas [Ollama](https://ollama.com) con un modelo (`ollama pull llama3.2`) y un bot de [@BotFather](https://t.me/BotFather).

```bash
git clone https://github.com/Fontihate/Telegram-Community-Bot.git
cd Telegram-Community-Bot
cp .env.example .env        # y pon tus claves
docker compose up -d --build
```

| Variable | Qué es |
|---|---|
| `TELEGRAM_TOKEN` | El token de BotFather |
| `ADMIN_ID` | Tu id numérico de Telegram |
| `OPENWEATHER_KEY` | Clave de OpenWeather, para `!tiempo` |
| `OLLAMA_MODEL` | El modelo que has descargado |
| `TIMEZONE` | Zona horaria, por ejemplo `Europe/Madrid` |

## 🧠 Decisiones técnicas

- **La conversación no sale de casa.** El resumen lo hace un modelo local y el historial se borra a las 3 horas.
- **Sin condiciones de carrera.** Cada mensaje llega en un hilo distinto: leer y guardar van juntos bajo un cerrojo, así que una pole nunca se pierde.
- **Los datos no se pisan.** Se escriben de forma atómica y, si un archivo aparece dañado, se aparta en vez de sobrescribirse.

## 🧪 Pruebas

`python test_bot.py`: no se conecta a Telegram ni a Ollama.

## 📄 Licencia

[MIT](LICENSE.txt) · Hecho por [Fontihate](https://github.com/Fontihate)
