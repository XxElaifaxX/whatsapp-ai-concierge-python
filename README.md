# 🤖 WhatsApp AI Concierge — Motor Modular de Atención al Cliente y Ventas

[![CI — Pytest Suite](https://github.com/XxElaifaxX/whatsapp-ai-concierge-python/actions/workflows/ci.yml/badge.svg)](https://github.com/XxElaifaxX/whatsapp-ai-concierge-python/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-Webhook%20API-009688?logo=fastapi&logoColor=white)
![Google Gemini](https://img.shields.io/badge/Google%20Gemini-google--genai-4285F4?logo=google&logoColor=white)
![SQLite](https://img.shields.io/badge/SQLite-Zero--Config-003B57?logo=sqlite&logoColor=white)

Motor conversacional **Open-Core** construido en Python con **FastAPI**, **Google Gemini API (`google-genai`)**, **SQLite zero-config** y **Strategy Pattern** para canales desacoplados. Diseñado para automatizar atención al cliente, consultas de precios/stock, captura de pedidos/leads y escalado inteligente a asesores humanos por WhatsApp.

> ✨ **Funciona al instante tras clonar:** Incluye un **simulador interactivo en terminal** y un **motor determinístico local de respaldo** cuando no hay `GEMINI_API_KEY` configurada. No necesitas webhooks, tarjetas ni números reales para probarlo.

---

## 🏗️ Arquitectura del Sistema

```mermaid
flowchart LR
    WA["WhatsApp Cloud API / CLI Simulator"] --> WH["Webhook Server (FastAPI) / Console Adapter"]
    WH --> ORC["Orchestrator (Rate Limit, Intent, Handoff, Leads)"]
    ORC --> CAT["Catalog Manager & SQLite Memory"]
    ORC --> AI["Conversational Engine (Gemini AI / Local Fallback)"]
    CAT --> AI
    AI --> ORC
    ORC --> WH
```

### Principios de Ingeniería Aplicados
- **Strategy Pattern en Canales (`adapters/`):** Cambia o agrega canales (`ConsoleSimulatorAdapter`, `MetaCloudAdapter`, Telegram, WebChat) sin tocar la lógica de negocio.
- **Persistencia Zero-Config (`core/database.py`):** Auto-genera el esquema SQLite (`conversations`, `messages`, `catalog_items`, `customer_leads`) al primer arranque y soporta `:memory:` para pruebas rápidas y aisladas.
- **Motor Híbrido con Degradación Elegante (`core/ai_engine.py`):**
  - Con `GEMINI_API_KEY`: inyecta catálogo exacto, FAQs e historial reciente en `google-genai` con reglas estrictas anti-alucinación para nunca inventar precios ni stock.
  - Sin `GEMINI_API_KEY` (o ante error de red): activa automáticamente el **motor determinístico local** con búsqueda por sinónimos, normalización de acentos y similitud difusa.
- **Orquestador de Producción (`core/orchestrator.py`):** Rate-limiting por usuario (ventana deslizante), detección de intención, captura automática de leads/pedidos en SQLite y escalado a humano (`"asesor"`, `"humano"`, `"soporte"`) pausando la IA hasta reactivación.

---

## ⚡ Prueba el Modo Consola en 30 Segundos

```bash
# 1. Clona el repositorio
git clone https://github.com/XxElaifaxX/whatsapp-ai-concierge-python.git
cd whatsapp-ai-concierge-python

# 2. Crea un entorno virtual e instala dependencias
python -m venv .venv
# Windows (PowerShell):
.venv\Scripts\Activate.ps1
# Linux / macOS:
# source .venv/bin/activate
pip install -r requirements.txt

# 3. Inicia el simulador interactivo (auto-crea SQLite y carga el catálogo demo)
python main.py --mode cli
```

### Ejemplos para probar en el simulador CLI
- `hola` → Saludo de bienvenida y menú guiado.
- `catalogo` → Lista todos los productos, precios y stock real desde SQLite.
- `¿Cuánto cuesta la portátil?` → Búsqueda semántica por sinónimos (`NovaBook Pro 14`, precio y stock exacto).
- `¿Tienen el AeroGlide Wireless Mouse?` → Detecta stock `0` e informa que está agotado.
- `¿Cuáles son los métodos de pago y envíos?` → Responde desde las FAQs del negocio.
- `quiero comprar 2 KeyForge Mechanical 75%` → Registra automáticamente un lead en `customer_leads` (compruébalo con `/leads`).
- `necesito un asesor humano` → Marca la sesión como `needs_human_handoff` y pausa respuestas automáticas (reactiva con `/reanudar`).

Comandos útiles dentro del simulador: `/catalogo`, `/historial`, `/leads`, `/estado`, `/reanudar`, `/nuevo`, `/salir`.

---

## 🌐 Conectar con WhatsApp Cloud API (Meta Graph API)

1. Copia el archivo de entorno y completa tus variables:
   ```bash
   cp .env.example .env
   ```
   Variables principales en `.env`:
   - `GEMINI_API_KEY` *(opcional)*: Tu clave de Google AI Studio para activar respuestas generativas con `gemini-4-hydrogen`.
   - `WHATSAPP_VERIFY_TOKEN`: Token secreto que configurarás en el panel de Meta Developers.
   - `WHATSAPP_ACCESS_TOKEN`: Token de acceso de WhatsApp Cloud API.
   - `WHATSAPP_PHONE_NUMBER_ID`: ID del número de teléfono en Meta Business.

2. Inicia el servidor webhook con FastAPI:
   ```bash
   python main.py --mode server
   ```

3. Expón tu servidor mediante HTTPS (VPS con Nginx/Caddy, Railway, Render o ngrok para pruebas) y configura en **Meta for Developers > WhatsApp > Configuration**:
   - **Callback URL:** `https://tu-dominio.com/webhook`
   - **Verify Token:** el mismo valor de `WHATSAPP_VERIFY_TOKEN`
   - Suscríbete al campo `messages`.

4. Verifica la salud del servicio en `GET http://localhost:8000/health`.

---

## 🛍️ Cómo Personalizar el Catálogo y FAQs

El archivo [`data/sample_catalog.json`](data/sample_catalog.json) contiene un catálogo ficticio de demostración (`NovaTech Store`). Para adaptarlo a cualquier negocio:

1. Edita `data/sample_catalog.json` (o crea tu propio archivo JSON con las secciones `products` y `faqs`).
2. Carga o actualiza el catálogo en SQLite en cualquier momento ejecutando:
   ```bash
   python main.py --seed-catalog
   # O indicando un archivo personalizado:
   python main.py --seed-catalog --catalog-file ruta/a/mi_catalogo.json
   ```

---

## 📁 Estructura del Proyecto

```text
whatsapp-ai-concierge-python/
├── adapters/
│   ├── base_channel.py          # Contrato abstracto (ABC) para canales de mensajería
│   ├── console_simulator.py     # Simulador CLI interactivo sin dependencias externas
│   └── meta_cloud_adapter.py    # Adaptador oficial para WhatsApp Cloud API (Meta Graph API)
├── api/
│   └── webhook_server.py        # Servidor FastAPI (GET /health, GET/POST /webhook)
├── core/
│   ├── ai_engine.py             # Motor híbrido Google Gemini + fallback determinístico local
│   ├── catalog_manager.py       # Gestor de catálogo/FAQ JSON -> SQLite con búsqueda semántica
│   ├── database.py              # Persistencia SQLite thread-safe (soporta :memory:)
│   └── orchestrator.py          # Rate-limiting, intención, handoff a humano y registro de leads
├── data/
│   └── sample_catalog.json      # Catálogo y FAQs genéricos de demostración
├── tests/
│   ├── conftest.py
│   ├── test_database_and_catalog.py
│   ├── test_ai_engine_and_orchestrator.py
│   └── test_webhook_api.py
├── utils/
│   └── logger.py                # Logging estructurado con RotatingFileHandler en logs/
├── .github/workflows/ci.yml     # Pipeline CI con pytest en cada push
├── config.py                    # Configuración tipada desde variables de entorno
├── main.py                      # Punto de entrada CLI (--mode cli | --mode server | --seed-catalog)
└── requirements.txt
```

---

## 🧪 Ejecutar la Suite de Pruebas

Todas las pruebas se ejecutan de forma completamente aislada utilizando SQLite en memoria (`:memory:`) y mocks sin consumo de API:

```bash
pytest -v
```

---

## 💼 Servicios y Personalización (Open-Core)

Este repositorio constituye el núcleo abierto (**Open-Core**) listo para pruebas y despliegues base. Si deseas llevar esta arquitectura a producción comercial adaptada a tu empresa, ofrezco módulos y servicios de implementación a medida:

- **🗄️ Integración de Inventario en Tiempo Real (Supabase / PostgreSQL / ERP):** Sincronización bidireccional de stock, precios dinámicos, reservas automáticas y catálogo multi-sucursal.
- **🧾 Cierre de Ventas con Validación de Comprobantes por OCR / Visión IA:** Recepción de fotos o PDFs de transferencias bancarias/pagos móviles por WhatsApp, extracción automática de monto y referencia, y pre-conciliación antifraude.
- **🖥️ Panel Administrativo de Escritorio / Web en Flet:** Bandeja unificada para monitorear conversaciones en vivo, responder tickets escalados (`needs_human_handoff`), editar catálogo y gestionar leads/pedidos en un clic.
- **☁️ Despliegue en Servidor / VPS 24/7:** Configuración completa con Docker, HTTPS (Nginx/Caddy), respaldos automáticos, monitoreo de logs y acompañamiento para la verificación de WhatsApp Cloud API.

¿Interesado en una implementación personalizada? Contáctame a través de mi perfil de GitHub: [@XxElaifaxX](https://github.com/XxElaifaxX).
