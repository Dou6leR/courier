# Courier Delivery Service — Опис проекту

Курсова робота з дисципліни «Бази даних». Платформа кур'єрської доставки по Львову з трьома ролями користувачів (**клієнт**, **кур'єр**, **адміністратор**), автоматичним розподілом замовлень, оптимізацією маршрутів із часовими вікнами, розрахунком вартості/квитанцій та контейнеризованою інфраструктурою на Docker Compose.

---

## Зміст

1. [Архітектурні рішення](#архітектурні-рішення)
2. [Стек технологій та інфраструктура](#стек-технологій-та-інфраструктура)
3. [Схема бази даних](#схема-бази-даних)
4. [Бекенд](#бекенд)
5. [Фронтенд](#фронтенд)
6. [API ендпоінти](#api-ендпоінти)
7. [Планування замовлень, розподіл та автоматизація](#планування-замовлень-розподіл-та-автоматизація)
8. [Додаткові функції та тестування](#додаткові-функції-та-тестування)
9. [Міграції БД (Alembic)](#міграції-бд-alembic)

---

## Архітектурні рішення

### 1. Контейнеризована топологія та same-origin проксі

```
┌─────────────────────────────────────────────────────────────────────────┐
│                             Браузер (SPA)                               │
│     React 18 + TypeScript + Vite + Tailwind v4 + TanStack Query v5      │
└───────────────────┬─────────────────────────────────┬───────────────────┘
                    │ /api/v1/*                       │ /osrm/*
                    ▼                                 ▼
┌─────────────────────────────────────────────────────────────────────────┐
│  Reverse Proxy: Nginx (:3001 у prod) або Vite Dev Server (:5174 у dev)  │
└───────────────────┬─────────────────────────────────┬───────────────────┘
                    │ http://backend:8000             │ http://osrm:5000
                    ▼                                 ▼
┌────────────────────────────────────┐   ┌────────────────────────────────┐
│       FastAPI (Python 3.14)        │   │ OSRM (lviv_oblast-latest.osrm) │
│   uvicorn (:8001 зовні / :8000)    │   │ 127.0.0.1:5001 (локальний MLD) │
└───────────────────┬────────────────┘   └────────────────────────────────┘
                    │ asyncpg / psycopg
                    ▼
┌────────────────────────────────────┐   ┌────────────────────────────────┐
│   PostgreSQL 17 (host :5434)       │◄──┤   pgAdmin 4 (127.0.0.1:5051)   │
│   Alembic + тригери + процедура    │   └────────────────────────────────┘
└────────────────────────────────────┘

Зовнішній сервіс:
  └── Nominatim API (OpenStreetMap) — forward/reverse геокодинг у браузері
```

**Ключові архітектурні принципи:**
- **Same-origin проксі (`/api/*` та `/osrm/*`):** як у production (Nginx), так і в dev (Vite), запити до API та OSRM ідуть через один origin. Це усуває проблеми з cross-origin `HttpOnly` cookie (`refresh_token`) і CORS-preflight та дозволяє запускати OSRM без прямого доступу з браузера до внутрішніх портів. При старті Nginx використовується динамічний DNS-резолвер (`127.0.0.11`), щоб фронтенд піднімався миттєво, навіть якщо OSRM ще ініціалізується.
- **Чіткий поділ `prod` і `dev` Compose-конфігурацій:** [docker-compose.yml](docker-compose.yml) описує базовий production-like стек (Nginx-статика, `uvicorn` без `--reload`, вимкнений `/api/v1/debug`), а [docker-compose.dev.yml](docker-compose.dev.yml) підключається явно поверх базового (`-f docker-compose.yml -f docker-compose.dev.yml`) і вмикає bind-mounts, Vite HMR, `uvicorn --reload` та `APP_CONFIG__DEBUG_CLOCK_ENABLED=true`.
- **Модульний моноліт на FastAPI:** кожен домен (`auth`, `users`, `orders`, `couriers`, `admins`, `payments`, `reviews`, `support`, `debug`) ізольований за схемою `controller (HTTP/DI) → service (бізнес-логіка/транзакції) → SQLAlchemy ORM / Pydantic schemas`.
- **Нормалізація та декомпозиція сутності замовлення:** таблиця `orders` розбита на `orders` (життєвий цикл і сторони), `order_cargos` (фізичні параметри вантажу), `order_logistics` (адреси, кур'єр, часове вікно і фактичний час) та `payments` (фінансовий стан). Маршрутний план кур'єра матеріалізовано в `courier_route_stops`, що дозволяє миттєво віддавати послідовність зупинок без повторної оптимізації на кожен `GET`.
- **Мультирольова модель через 1:1 таблиці профілів:** замість одного enum-поля в `users` ролі представлені окремими таблицями `clients`, `couriers`, `admins` із `user_id` як `PK + FK`. Один користувач може одночасно мати кілька ролей (наприклад, бути і клієнтом, і кур'єром).
- **Дворівнева цілісність даних і захист від race conditions:** бізнес-правила контролюються на рівні сервісів (із рядковим блокуванням `SELECT ... FOR UPDATE` та вкладеними точками збереження `begin_nested()` для часткових відкатів) і додатково страхуються на рівні PostgreSQL (`CHECK`-обмеженнями, унікальними індексами, тригерами перевірки переходів статусів і перерахунку рейтингу).
- **Розділення метрик маршрутизації (Haversine vs OSRM):** бекенд виконує швидке комбінаторне перебирання варіантів вставки в оптимізаторі за формулою Гаверсина (`× 1.3` коефіцієнт об'їзду, `20 км/год`, `5 хв` на зупинку) без мережевих затримок, а фронтенд візуалізує реальну геометрію доріг Львова через локальний OSRM з LRU-кешем (256 сегментів) і деградацією до прямих ліній при його недоступності.

---

## Стек технологій та інфраструктура

### Бекенд

| Технологія | Призначення |
|---|---|
| FastAPI | Асинхронний веб-фреймворк + OpenAPI |
| SQLAlchemy 2.x (`asyncpg`) | Асинхронний ORM та запити |
| Alembic (`psycopg`) | Версіоновані міграції, тригери, збережена процедура |
| Pydantic v2 + `pydantic-settings` | Валідація DTO та конфігурація з `.env` (`APP_CONFIG__*`) |
| `bcrypt` + `asyncio.to_thread` | Неблокуюче хешування паролів (обмеження до 72 байтів UTF-8) |
| PyJWT | Access (15 хв) + Refresh (7 днів) JWT |
| `email-validator` | Валідація email |
| `uvicorn` | ASGI-сервер |
| `uv` | Менеджер залежностей і відтворюваний `uv.lock` |
| `pytest` + `pytest-asyncio` + `httpx` | Інтеграційні й модульні тести |
| `ruff` | Лінтер Python |

### Фронтенд

| Технологія | Призначення |
|---|---|
| React 18 + TypeScript | UI-фреймворк і сувора типізація |
| Vite 5 | Збірка (prod) та HMR + proxy (dev) |
| Tailwind CSS v4 + `shadcn/ui` (Radix) | Стилізація та набір UI-компонентів |
| React Router v6 | Маршрутизація з `ProtectedRoute` за роллю |
| TanStack React Query v5 | Серверний стан, інфініт-скрол, 5-сек поллінг |
| Zod | Клієнтські схеми валідації |
| Leaflet + `react-leaflet` | Інтерактивні карти |
| `axios` | HTTP-клієнт із silent refresh інтерцептором |
| `recharts` / `lucide-react` / `sonner` | Графіки аналітики, іконки, toast-сповіщення |

### Контейнерний стек (Docker Compose)

| Сервіс | Порт (host → container) | Призначення |
|---|---|---|
| `db` (`postgres:17-alpine`) | `5434 → 5432` | Основна БД (`courier`) і тестова (`courier_test`) |
| `backend` (Python 3.14 + `uv`) | `8001 → 8000` | Автоміграція `alembic upgrade head` при старті + API + `/health` |
| `frontend` (Nginx / Vite) | `3001 → 80` (prod) / `5174 → 5173` (dev) | SPA + проксі `/api/` та `/osrm/` |
| `osrm` (`osrm-backend`) | `127.0.0.1:5001 → 5000` | Локальний MLD-роутер по Львівській області (`lviv_oblast-latest.osrm`, автопідготовка через `osrm/init.sh` при першому запуску) |
| `pgadmin` (`dpage/pgadmin4`) | `127.0.0.1:5051 → 80` | Веб-адміністрування БД з передконфігурованим `pgadmin/servers.json` |

---

## Схема бази даних

### ER-діаграма (таблиці та зв'язки)

```
users ────────────────────────────────────────────────────────────────────
  id (PK), full_name, phone (UNIQUE), email (UNIQUE),
  password_hash, is_active, created_at, updated_at

    │           │            │
    ▼           ▼            ▼
 clients     couriers      admins
 (user_id    (user_id      (user_id
  FK→PK)      FK→PK)       FK→PK)

clients ──────────────────────────────────────────────────────────────────
  user_id (PK, FK users.id CASCADE)
  └─ relations: sent_orders, received_orders

couriers ─────────────────────────────────────────────────────────────────
  user_id (PK, FK users.id CASCADE)
  transport_id (FK transports.id SET NULL)
  is_available, rating_avg (Numeric 3,2)
  last_known_lat, last_known_lon (Numeric 9,6), last_location_at

admins ───────────────────────────────────────────────────────────────────
  user_id (PK, FK users.id CASCADE)

transports ───────────────────────────────────────────────────────────────
  id (PK), model, type (bike|scooter|car|van|truck)
  max_weight (Numeric 10,2 CHECK > 0), max_volume (Numeric 10,2 CHECK > 0)

addresses ────────────────────────────────────────────────────────────────
  id (PK), city, street, building, apartment (nullable)
  lat (Numeric 9,6), lon (Numeric 9,6)

orders ───────────────────────────────────────────────────────────────────
  id (PK), status (pending|assigned|picked_up|delivered|cancelled)
  is_confirmed, created_at, created_by_user_id (FK users.id)
  sender_id (FK clients.user_id), recipient_id (FK clients.user_id)
  CHECK (sender_id <> recipient_id)

order_cargos ─────────────────────────────────────────────────────────────
  order_id (PK, FK orders.id CASCADE)
  weight (Numeric 10,2 CHECK > 0), volume (Numeric 10,3 CHECK > 0)
  special_instructions (1000 chars)

order_logistics ──────────────────────────────────────────────────────────
  order_id (PK, FK orders.id CASCADE)
  pickup_address_id (FK addresses.id), delivery_address_id (FK addresses.id)
  courier_id (FK couriers.user_id SET NULL)
  requested_pickup_from, requested_pickup_to (DateTime, CHECK to > from)
  actual_pickup_time, actual_delivery_time (DateTime, nullable)

payments ─────────────────────────────────────────────────────────────────
  id (PK), order_id (FK orders.id UNIQUE CASCADE)
  amount (Numeric 12,2 CHECK >= 0), payment_method (cash|card|online)
  paid_at (nullable), refunded_at (nullable)

reviews ──────────────────────────────────────────────────────────────────
  id (PK), order_id (FK orders.id CASCADE)
  author_user_id (FK users.id), rating (1..5 CHECK)
  comment (2000 chars, nullable), created_at, updated_at
  UNIQUE(order_id, author_user_id)

courier_route_stops ──────────────────────────────────────────────────────
  id (PK), courier_id (FK couriers.user_id CASCADE)
  plan_date (Date), seq (int), order_id (FK orders.id CASCADE)
  stop_type (pickup|delivery), estimated_arrival_time (DateTime)
  UNIQUE(courier_id, plan_date, seq)
```

### Базові механізми PostgreSQL (тригери, процедура, індекси)

- **Тригери перерахунку рейтингу кур'єра:**
  - `trg_recalc_courier_rating` (`AFTER INSERT OR UPDATE OF rating, order_id OR DELETE ON reviews`) і `trg_recalc_courier_rating_logistics` (`AFTER UPDATE OF courier_id ON order_logistics`) автоматично оновлюють `couriers.rating_avg` через функцію `fn_recalc_courier_rating_for()`.
- **Тригер валідації життєвого циклу замовлення:**
  - `trg_validate_order_status` (`BEFORE UPDATE OF status ON orders`) не дозволяє невалідні переходи статусів на рівні БД (дозволено: `pending → assigned | cancelled`, `assigned → picked_up | delivered | pending | cancelled`, `picked_up → delivered | cancelled`).
- **Збережена процедура аналітики:**
  - `sp_analytics_summary(p_date_from, p_date_to, p_service_fee, ...)` розраховує виручку, загальний обіг, кількість доставок, відсоток виконання, активних кур'єрів та середній час доставки.
- **Індекси продуктивності:**
  - Індекси на `orders(sender_id)`, `orders(recipient_id)`, `orders(status)`, `orders(created_at)`, `order_logistics(courier_id)`, `order_logistics(requested_pickup_from)`.

### Перелік Enum типів

| Enum | Значення |
|---|---|
| `UserRole` | `client`, `courier`, `admin` |
| `OrderStatus` | `pending`, `assigned`, `picked_up`, `delivered`, `cancelled` |
| `PaymentMethod` | `cash`, `card`, `online` |
| `TransportType` | `bike`, `scooter`, `car`, `van`, `truck` |
| `RouteStopType` | `pickup`, `delivery` |

---

## Бекенд

### Структура

```
backend/
├── main.py                          # FastAPI app, CORS, /health, lifespan
├── entrypoint.sh                    # Автопрогін Alembic + запуск uvicorn (--reload у dev)
├── core/
│   ├── config.py                    # Settings (DB, Auth, Cors, Support, debug_clock_enabled)
│   ├── enums.py                     # UserRole enum
│   ├── debug_clock.py               # Thread-safe override часу для dev-тестування
│   ├── auth/
│   │   ├── jwt.py                   # create/decode access і refresh JWT
│   │   ├── password.py              # bcrypt hash/verify (<=72 байт) + async wrappers
│   │   ├── roles.py                 # resolve_user_roles з БД
│   │   └── dependencies.py          # get_current_user (is_active check) + require_roles
│   ├── models/                      # SQLAlchemy 2.0 моделі
│   ├── schemas/                     # Pydantic v2 схеми (auth, user, order, courier, ...)
│   └── routing/
│       └── optimizer.py             # RouteOptimizer (Best-Insertion + capacity constraints)
├── api/v1/
│   ├── __init__.py                  # Збірка роутерів (+ debug_router лише в dev)
│   ├── auth/                        # Реєстрація, логін, refresh, logout, додавання ролей
│   ├── users/                       # Профіль і перевірка телефону клієнта
│   ├── orders/                      # Замовлення, підтвердження, try_assign, оплата, відгуки
│   ├── couriers/                    # Профіль, транспорт, локація, маршрут, RoutePlannerService
│   ├── admins/                      # Користувачі, замовлення, статистика /stats, аналітика
│   ├── payments/                    # PaymentService (оплата, квитанція)
│   ├── reviews/                     # ReviewService
│   └── debug/                       # Ендпоінти керування debug_clock
├── actions/
│   ├── create_admin.py              # CLI створення/підвищення адміністратора
│   └── populate_db.py               # CLI генерація реалістичних тестових даних по Львову
├── tests/                           # Набір pytest + pytest-asyncio тестів (12 кейсів)
└── alembic/                         # 13 міграцій БД
```

### Аутентифікація, безпека та валідація

- **Access Token (15 хв):** передається у заголовку `Authorization: Bearer ...` і зберігається на клієнті виключно в пам'яті.
- **Refresh Token (7 днів):** зберігається в `HttpOnly` cookie з `samesite="lax"`, `path="/api/v1/auth"` і конфігурованим `cookie_secure`.
- **Перевірка доступу:** `require_roles(*roles)` виконується через `get_current_user`, що гарантує миттєве блокування деактивованих (`is_active=False`) акаунтів і читання актуальних ролей із БД на кожному захищеному запиті.
- **Валідація даних (Pydantic):**
  - Ім'я: укр/лат літери, пробіли, апостроф, дефіс (2–255 символів).
  - Телефон: строгий формат `+380XXXXXXXXX`.
  - Пароль: `6–128` символів і не більше `72` байтів UTF-8 для коректної роботи `bcrypt`.
  - Час забору `requested_pickup_from`: обов'язково timezone-aware `datetime`.
  - Вага/об'єм: `(0, 10_000]` кг і `(0, 1_000]` м³ (об'єм зберігається з точністю до 3 знаків — `Numeric(10, 3)`).

### Ціноутворення

```
Вартість = PRICE_BASE (100.00₴)
         + round(weight × PRICE_PER_KG (2.00₴/кг), 2)
         + round(round(volume, 3) × PRICE_PER_M3 (500.00₴/м³), 2)
         + SERVICE_FEE (50.00₴)
```

---

## Фронтенд

### Структура

```
frontend/src/
├── App.tsx, main.tsx, routes.tsx
├── lib/
│   ├── api.ts              # axios + silent refresh interceptor
│   ├── osrm.ts             # OSRM клієнт (/osrm або VITE_OSRM_URL) + LRU-кеш (256 маршрутів)
│   ├── leaflet.ts          # Спільна ініціалізація стандартних маркерів Leaflet
│   └── queryClient.ts      # React Query конфігурація
├── components/
│   ├── common/             # PhoneInput, PhoneButton, ImageWithFallback
│   ├── layout/             # ClientLayout, CourierLayout, AdminLayout
│   └── ui/                 # Компоненти shadcn/ui (Radix)
└── features/
    ├── auth/               # LoginPage, AdminLoginPage, RegisterPage, AuthContext, ProtectedRoute
    ├── client/             # Створення доставки, деталі, трекінг, архів, квитанція, профіль
    ├── courier/            # Дашборд з картою, маршрути по днях, історія, профіль, useAutoDrive
    ├── admin/              # Замовлення, користувачі, аналітичні звіти (recharts)
    ├── recipient/          # Підтвердження доставки контрагентом
    └── debug/              # Панель часу DebugClockControls (лише в dev)
```

### Основні клієнтські механізми

- **`AuthContext` та ізоляція кешу:** при завантаженні SPA виконується silent `POST /auth/refresh`, при виході або `401` весь кеш React Query очищається (`qc.clear()`), щоб дані попереднього користувача не залишалися в пам'яті.
- **Реактивні оновлення:** активні замовлення (`assigned`, `picked_up`) та маршрут кур'єра оновлюються поллінгом кожні 5 секунд.
- **Розділення `dev` і `prod`:** демо-режим кур'єра (телепортація кліком по карті, автодрайв, `DebugClockControls`) жорстко обмежений прапорцем `import.meta.env.DEV`.

---

## API ендпоінти

### Аутентифікація (`/api/v1/auth`)

| Метод | Шлях | Опис | Авторизація |
|---|---|---|---|
| `POST` | `/register/client` | Реєстрація клієнта | — |
| `POST` | `/register/courier` | Реєстрація кур'єра | — |
| `POST` | `/login` | Вхід | — |
| `POST` | `/refresh` | Оновлення access-токена | Refresh Cookie |
| `POST` | `/logout` | Вихід (очищення cookie) | — |
| `GET` | `/me` | Поточний користувач | JWT |
| `POST` | `/roles/client` | Додати роль клієнта | JWT |
| `POST` | `/roles/courier` | Додати роль кур'єра | JWT |

### Користувачі (`/api/v1/users`)

| Метод | Шлях | Опис | Авторизація |
|---|---|---|---|
| `PATCH` | `/me` | Редагування профілю | JWT |
| `GET` | `/check-phone` | Перевірка номера контрагента (`+380XXXXXXXXX`) | JWT + `client` |

### Замовлення (`/api/v1/orders`)

| Метод | Шлях | Опис | Авторизація |
|---|---|---|---|
| `POST` | `/` | Створити заявку на доставку | JWT + `client` |
| `GET` | `/mine` | Мої замовлення (фільтри, пагінація) | JWT + `client` |
| `GET` | `/{id}` | Деталі замовлення | JWT + `client` |
| `POST` | `/{id}/confirm` | Підтвердити заявку контрагентом (опц. зміна адреси) | JWT + `client` |
| `POST` | `/{id}/pay` | Оплатити замовлення | JWT + `client` (відправник) |
| `GET` | `/{id}/receipt` | Квитанція клієнта | JWT + `client` |
| `POST` | `/{id}/reviews` | Залишити відгук (після `DELIVERED`) | JWT + `client` |

### Кур'єри (`/api/v1/couriers`)

| Метод | Шлях | Опис | Авторизація |
|---|---|---|---|
| `GET` | `/me` | Профіль та транспорт кур'єра | JWT + `courier` |
| `POST` | `/me/location` | Оновити геолокацію + ETA + retry призначень | JWT + `courier` |
| `PATCH` | `/me` | Переключити доступність (`is_available`) | JWT + `courier` |
| `PUT` | `/me/transport` | Додати/оновити транспорт + перебудова маршрутів | JWT + `courier` |
| `DELETE` | `/me/transport` | Прибрати транспорт (якщо немає активних доставок) | JWT + `courier` |
| `GET` | `/me/route` | Маршрут на вибрану дату | JWT + `courier` |
| `GET` | `/me/route/days` | Дні з активними зупинками | JWT + `courier` |
| `GET` | `/me/stats` | Агрегована статистика доставок і заробітку (`last_month` / `all`) | JWT + `courier` |
| `GET` | `/orders/mine` | Список замовлень кур'єра | JWT + `courier` |
| `GET` | `/orders/{id}` | Деталі замовлення | JWT + `courier` |
| `GET` | `/orders/{id}/receipt` | Деталі виплати кур'єру | JWT + `courier` |
| `POST` | `/orders/{id}/status` | Зміна статусу (`PICKED_UP` / `DELIVERED`) | JWT + `courier` |

### Адміністрування (`/api/v1/admins`)

| Метод | Шлях | Опис | Авторизація |
|---|---|---|---|
| `GET` | `/users` | Список користувачів (`limit` 1..100, пошук, роль) | JWT + `admin` |
| `GET` | `/users/stats` | Лічильники користувачів (`total`, `clients`, `couriers`) | JWT + `admin` |
| `PATCH` | `/users/{id}/status` | Активація/деактивація (з каскадним звільненням) | JWT + `admin` |
| `GET` | `/orders` | Список замовлень (`limit` 1..100, статус, пошук) | JWT + `admin` |
| `GET` | `/orders/stats` | Лічильники замовлень (`active`, `completed`, `cancelled`) | JWT + `admin` |
| `GET` | `/orders/{id}` | Деталі замовлення | JWT + `admin` |
| `POST` | `/orders/{id}/cancel` | Скасувати замовлення + очистити маршрут кур'єра | JWT + `admin` |
| `POST` | `/orders/{id}/refund` | Повернути кошти (для скасованого замовлення) | JWT + `admin` |
| `GET` | `/analytics/summary` | Зведена аналітика (`sp_analytics_summary`) | JWT + `admin` |
| `GET` | `/analytics/daily` | Щоденна аналітика для графіків | JWT + `admin` |

### Підтримка та Дебаг

| Метод | Шлях | Опис | Авторизація / Умова |
|---|---|---|---|
| `GET` | `/api/v1/support/contact` | Телефон підтримки | JWT |
| `GET` / `PUT` / `DELETE` | `/api/v1/debug/now` | Отримання / фіксація / скидання фейкового часу | Лише коли `APP_CONFIG__DEBUG_CLOCK_ENABLED=true` |
| `GET` | `/health` | Перевірка працездатності API + PostgreSQL | — |

---

## Планування замовлень, розподіл та автоматизація

Ця підсистема є ядром платформи та поєднує двостороннє узгодження замовлення, багатокритеріальний розподіл кур'єрів, алгоритмічну оптимізацію маршрутів та фонову реактивну автоматизацію.

### 1. Планування та життєвий цикл замовлення

1. **Формування заявки ініціатором:** відправник або отримувач вибирає 2-годинний часовий слот (`10:00–12:00`, `12:00–14:00`, `14:00–16:00`, `16:00–18:00` або `18:00–20:00`) на сьогодні чи завтра в таймзоні `Europe/Kyiv`, вказує масу, об'єм, обидві адреси з координатами на карті, спосіб оплати та телефон активного контрагента.
   - Створюється замовлення в статусі `PENDING` з `is_confirmed = false` і запис `Payment` з фіксованою розрахованою сумою.
   - 2-годинне вікно `[requested_pickup_from, requested_pickup_to]` задає **загальний гарантований слот виконання**: за бізнес-логікою сервісу кур'єр має і забрати, і доставити посилку в межах цього вікна.
2. **Двостороннє підтвердження (`OrderService.confirm`):** інша сторона (не `created_by_user_id`) підтверджує замовлення і за потреби уточнює свою адресу (`pickup_address` — лише відправник, `delivery_address` — лише отримувач).
   - Замовлення в статусі `CANCELLED` підтверджувати заборонено.
   - Одразу після `is_confirmed = true` у вкладеній точці збереження (`begin_nested()`) запускається автопризначення `AssignmentService.try_assign()`.
3. **Виконання та фінанси:**
   - Кур'єр рухається по впорядкованому списку зупинок `courier_route_stops` (`ASSIGNED → PICKED_UP → DELIVERED`), причому систему захищено від перестрибування черги зупинок (`_next_active_stop`) і дозволено завершувати доставлення після опівночі, якщо посилку забрано напередодні (`plan_date <= today`).
   - Відправник може оплатити замовлення (доки воно не скасоване; рядок `Payment` блокується через `FOR UPDATE`).
   - Після `DELIVERED` кожна зі сторін може залишити по 1 відгуку.

```
                  (ініціатор)                 (контрагент)                   (автоматика / кур'єр)
[Створення] ──► status=PENDING ──► confirm() ──► is_confirmed=true ──► try_assign() ──► status=ASSIGNED
                is_confirmed=false                                         │                   │
                     │                                                     ▼                   ▼
                     └─── (адмін cancel / деактивація) ───────────► status=CANCELLED      PICKED_UP
                                                                           ▲                   │
                                                                           └──── (cancel) ─────▼
                                                                                           DELIVERED
```

---

### 2. Алгоритм інтелектуального розподілу кур'єрів (`AssignmentService.try_assign`)

Коли замовлення готове до розподілу (`status == PENDING`, `is_confirmed == True`, задані координати обох адрес), система виконує наступний конвеєр:

1. **Блокування замовлення (`SELECT ... FOR UPDATE OF orders`):** виключає подвійне призначення одного й того ж замовлення при паралельних викликах (наприклад, при одночасному `confirm` і пінгу геолокації іншого кур'єра).
2. **Відбір технічно сумісних кандидатів (`_load_eligible`):**
   - `Courier.is_available == True`
   - закріплений транспорт (`transport_id IS NOT NULL`), який уміщує замовлення (`max_weight >= cargo.weight` та `max_volume >= cargo.volume`)
   - відомі поточні координати кур'єра (`last_known_lat`, `last_known_lon`).
3. **Симуляція маршруту для кожного кандидата (`_simulate_with_new`):**
   - Для цільової дати (`plan_date`) завантажуються всі активні замовлення кур'єра (`ASSIGNED` і `PICKED_UP`).
   - Для `PICKED_UP` посилок ураховується поточне бортове завантаження (`initial_load_weight`, `initial_load_volume`) і лише точка `delivery`.
   - Для `ASSIGNED` (включно з новим кандидатом) будуються пари `(pickup, delivery)`.
   - Запускається `RouteOptimizer.build_route()` — якщо новий маршрут неможливий по вантажопідйомності або об'єму на будь-якому відрізку, кандидат відсіюється.
4. **Перевірка часових вікон (`compute_stop_etas` + `find_violating_order_ids`):**
   - Для отриманої послідовності зупинок обчислюються прогнозовані моменти прибуття (`ETA`) з урахуванням:
     - стартового часу `plan_base_time(plan_date)`: для сьогодні — `now_utc()`, для майбутніх днів — `09:00 Europe/Kyiv`;
     - часу в дорозі: `(haversine_km × 1.3) / 20 км/год`;
     - примусового очікування на точці забору, якщо кур'єр приїжджає раніше `requested_pickup_from`;
     - часу обслуговування на кожній зупинці (`STOP_DURATION = 5 хв`).
   - Перевіряється, що **і `pickup`, і `delivery`** для нового та всіх уже наявних активних замовлень кур'єра (`ASSIGNED` і `PICKED_UP`) залишаються в межах їхніх 2-годинних вікон `[requested_pickup_from, requested_pickup_to]`. Якщо нове замовлення «зсуває» чийсь дедлайн — кандидат відсіюється.
5. **Балансування навантаження з урахуванням класу транспорту (`effective_load`):**
   Щоб кур'єри на авто/фургонах не забирали собі всі дрібні замовлення лише через великий ліміт вантажу, а піші/велокур'єри не залишались без роботи (і навпаки — легкі замовлення не перевантажували кур'єрів перед важкими), система обчислює нормовану метрику завантаження:

   $$\text{raw\_cap} = \text{max\_weight} \times \text{max\_volume}, \quad t = \frac{\text{raw\_cap} - \min(\text{cap})}{\max(\text{cap}) - \min(\text{cap})} \in [0, 1]$$
   $$\text{capacity\_factor} = 1.0 + (\text{MAX\_CAPACITY\_FACTOR} - 1.0) \cdot t \quad (\text{де } \text{MAX\_CAPACITY\_FACTOR} = 2.0)$$
   $$\text{heaviness} = \frac{1}{2}\left(\frac{\text{cargo.weight}}{\max(W)} + \frac{\text{cargo.volume}}{\max(V)}\right)$$
   $$\text{effective\_load} = \frac{\text{active\_load}}{\text{capacity\_factor}} - \text{heaviness} \cdot (\text{capacity\_factor} - 1.0)$$

   - `active_load` — кількість активних/виконаних замовлень кур'єра.
   - Більший транспорт має `capacity_factor → 2.0`, тож витримує вдвічі більше замовлень із тим самим `effective_load` і отримує бонус за важкий/об'ємний вантаж (`-heaviness * (capacity_factor - 1)`).

   **Приклади розрахунків на реальних лімітах транспорту з `TRANSPORT_CAPACITY` ([populate_db.py](file:///C:/My%20files/Projects/GH/courier/backend/actions/populate_db.py#L85-L91)):**
   - `BIKE`: `15 кг`, `0.2 м³` (`raw_cap = 3.0`)
   - `VAN`: `1500 кг`, `10.0 м³` (`raw_cap = 15 000`)
   - `TRUCK`: `10 000 кг`, `60.0 м³` (`raw_cap = 600 000`)

   **Приклад A — легке й мале замовлення (`2 кг`, `0.01 м³`) → виграє `BIKE`:**
   1. Оскільки вантаж уміщується в будь-який транспорт, у `_load_eligible` залишаються всі класи (`min_cap = 3.0`, `max_cap = 600 000`, `max_w = 10 000`, `max_v = 60.0`):
      - `BIKE`: $t = 0.0 \Rightarrow \text{capacity\_factor} = 1.0$
      - `TRUCK`: $t = \frac{600000 - 3}{600000 - 3} = 1.0 \Rightarrow \text{capacity\_factor} = 2.0$
   2. Коефіцієнт важкості вантажу мізерний:
      $$\text{heaviness} = \frac{1}{2}\left(\frac{2}{10000} + \frac{0.01}{60}\right) = \frac{0.0002 + 0.000167}{2} \approx 0.00018$$
   3. Припустимо, у велокур'єра `active_load = 1`, а у вантажівки вже `active_load = 3` (або навіть `0` проти `1` у `TRUCK`):
      - `BIKE` (`active_load = 1`): $\text{effective\_load} = \frac{1}{1.0} - 0.00018 \cdot (1.0 - 1.0) = \mathbf{1.0000}$
      - `TRUCK` (`active_load = 3`): $\text{effective\_load} = \frac{3}{2.0} - 0.00018 \cdot (2.0 - 1.0) = 1.5000 - 0.00018 = \mathbf{1.4998}$
      *(а за `active_load = 0` у `BIKE` проти `1` у `TRUCK`: $0.0000 < 0.4998$)*
   4. **Результат:** для дрібної посилки бонус `-heaviness` для вантажівки практично нульовий ($0.00018$), тому щойно вантажівка має хоча б трохи вищу частку завантаження (навіть `1` проти `0`, або `3` проти `1`), дрібне замовлення отримує **`BIKE`** (`1.0000 < 1.4998`).

   **Приклад B — важке й об'ємне замовлення (`1200 кг`, `8.0 м³`) → виграє `TRUCK`:**
   1. Етап `_load_eligible` одразу відсіює `BIKE` (`15 кг`), `SCOOTER` (`50 кг`) і `CAR` (`500 кг`). Серед кандидатів залишаються лише `VAN` (`min_cap = 15 000`) та `TRUCK` (`max_cap = 600 000`, `max_w = 10 000`, `max_v = 60.0`):
      - `VAN`: $t = 0.0 \Rightarrow \text{capacity\_factor} = 1.0$
      - `TRUCK`: $t = 1.0 \Rightarrow \text{capacity\_factor} = 2.0$
   2. Коефіцієнт важкості відчутний:
      $$\text{heaviness} = \frac{1}{2}\left(\frac{1200}{10000} + \frac{8.0}{60}\right) = \frac{0.12 + 0.1333}{2} \approx 0.1267$$
   3. Припустимо, у `VAN` `active_load = 1`, а у `TRUCK` уже вдвічі більше замовлень (`active_load = 2`):
      - `VAN` (`active_load = 1`): $\text{effective\_load} = \frac{1}{1.0} - 0.1267 \cdot (1.0 - 1.0) = \mathbf{1.0000}$
      - `TRUCK` (`active_load = 2`): $\text{effective\_load} = \frac{2}{2.0} - 0.1267 \cdot (2.0 - 1.0) = 1.0000 - 0.1267 = \mathbf{0.8733}$
   4. **Результат:** попри вдвічі більшу кількість активних замовлень, **`TRUCK`** має менший `effective_load` (`0.8733 < 1.0000`) завдяки доданку `-heaviness * (capacity_factor - 1)` і забирає важкий вантаж, залишаючи менший транспорт вільним для відповідних за габаритами замовлень.
6. **Фінальне ранжування та закріплення (зважений скоринг):**
   Щоб географія та рейтинг не блокувалися мікрорізницями `effective_load` і `ETA` (як у жорсткому кортежі), усі допустимі кандидати ранжуються за зваженою функцією штрафу `score` (мінімізується, `AssignmentService._rank_candidates`):

   $$\Delta\text{load} = \text{effective\_load} - \min(\text{effective\_load}), \quad \Delta\text{eta} = \frac{(\text{new\_delivery\_eta} - \min(\text{eta}))_{\text{хв}}}{60.0}$$
   $$\text{rating\_penalty} = \frac{5.0 - \text{effective\_rating}}{5.0}, \quad \text{де } \text{effective\_rating} = \begin{cases} \text{rating\_avg}, & \text{rating\_avg} > 0 \\ 4.0, & \text{rating\_avg} = 0 \text{ (новачок)} \end{cases}$$
   $$\text{score} = 0.5 \cdot \Delta\text{load} + 0.4 \cdot \Delta\text{eta} + 0.1 \cdot \text{rating\_penalty}$$

   - **Ваги (`0.5 / 0.4 / 0.1`):** навантаження залишається головним чинником, але суттєва перевага в часі доставки (норма `ETA_SCALE_MINUTES = 60.0` хв) або високий рейтинг за близьких `ETA` реально впливають на вибір.
   - **Захист новачків (`NEUTRAL_UNRATED_RATING = 4.0`):** кур'єри без відгуків (`rating_avg = 0`) отримують нейтральний рейтинг `4.0`, щоб не програвати всі перші замовлення.
   - При рівному `score` використовується tie-breaker `(new_delivery_eta, -effective_rating, courier_id)`.
   - Обраний кур'єр блокується (`FOR UPDATE`), замовлення переводиться в `ASSIGNED`, і одразу викликається `RoutePlannerService.rebuild(..., reassign=False)`.

---

### 3. Оптимізатор маршрутів (`RouteOptimizer`)

Задача належить до класу **PDPTW / Capacitated Dial-a-Ride**: для кожного замовлення треба відвідати `pickup` строго перед `delivery`, не перевищуючи `max_weight` і `max_volume` транспорту в жодній точці маршруту.

- **Евристика Best-Insertion (`build_route`):**
  1. Спочатку в порожній маршрут по черзі вставляються всі `pending_deliveries` (посилки вже на борту в статусі `PICKED_UP`), з мінімізацією сумарної довжини маршруту.
  2. Далі для кожної нової пари `(pickup, delivery)` перебираються всі допустимі пари позицій $(i, k)$ де $0 \le i \le k \le n$: `route[:i] + [pickup] + route[i:k] + [delivery] + route[k:]`.
  3. Для кожної перестановки `_capacity_ok()` перевіряє початковий бортовий вантаж (`initial_load_weight`, `initial_load_volume`) і кумулятивну суму (`+1` на pickup, `-1` на delivery) на кожній зупинці.
  4. Обирається пара $(i, k)$ з мінімальною сумарною довжиною маршруту. Якщо жодна пара не задовольняє обмеження місткості — піднімається `RouteInfeasibleError`.

---

### 4. Автоматизація планування, перерозподілу та відновлення (`RoutePlannerService` + фонові тригери)

Система автоматично підтримує маршрути в актуальному стані без ручного втручання диспетчера:

| Подія | Автоматична реакція системи |
|---|---|
| **Підтвердження замовлення (`confirm`)** | Миттєва спроба призначити кур'єра (`try_assign`) і зберегти зупинки в `courier_route_stops`. |
| **Оновлення GPS-локації кур'єра (`POST /couriers/me/location`)** | 1) `RoutePlannerService.touch_etas()` перераховує ETA зупинок на сьогодні від нової позиції (лише для активних замовлень);<br>2) `_retry_pending_assignments()` сканує всі підтверджені `PENDING`-замовлення на найближчі 24 год (вікно яких ще не минуло) і пробує їх призначити. |
| **Кур'єр вмикає зміну (`is_available = true`)** | Запуск `_retry_pending_assignments()` — вільний кур'єр одразу підхоплює накопичені замовлення в черзі. |
| **Кур'єр вимикає зміну (`is_available = false`)** | `_release_future_orders()` залишає кур'єру сьогоднішні замовлення, але всі `ASSIGNED`-замовлення на майбутні дні повертає в `PENDING`, перебудовує маршрути і пробує перепризначити іншим кур'єрам через `try_assign()`. |
| **Зміна транспорту кур'єром (`PUT /me/transport`)** | Перераховує маршрути кур'єра (`RoutePlannerService.rebuild`) на всі дні з активними замовленнями; якщо транспорт став меншим і частина `ASSIGNED` замовлень не вміщується або порушує вікна — вони автоматично знімаються. |
| **Порушення 2-годинного вікна при `rebuild()`** | Замовлення (`ASSIGNED`), чиї pickup або delivery вийшли за межі `[requested_pickup_from, requested_pickup_to]`, переводяться у `PENDING`, маршрут перераховується рекурсивно (до `MAX_REBUILD_DEPTH = 3`), а зняті замовлення при `reassign=True` намагаються знайти іншого кур'єра. |
| **Зміна статусу (`PICKED_UP` / `DELIVERED`)** | Проставляє `actual_pickup_time` / `actual_delivery_time` і перебудовує залишок маршруту на дату замовлення. |
| **Скасування адміном / деактивація користувача** | При скасуванні замовлення (`AdminOrderService.cancel_order`) очищається `courier_id` і перераховується маршрут кур'єра; при деактивації кур'єра його `ASSIGNED` замовлення звільняються і перерозподіляються, при деактивації клієнта — його незавершені `PENDING`/`ASSIGNED` замовлення скасовуються з перебудовою маршрутів зачеплених кур'єрів. |

---

## Додаткові функції та тестування

### 1. Квитанція та виплата кур'єру
Деталізований чек ([PaymentService.receipt](backend/api/v1/payments/services/payment_service.py)) формує розбивку з тими самими округленими доданками, що й `calculate_price()`:
- **Для клієнта (відправника / отримувача):** Базова вартість (`100.00₴`), Вага (`weight × 2₴`), Об'єм (`volume × 500₴`), Сервісний збір (`+50.00₴`) → `Разом`.
- **Для призначеного кур'єра (деталі виплати):** ті самі позиції включно з `Сервісний збір (+50.00₴)` та окремим рядком утримання `Комісія платформи (-50.00₴)`, тому сума рядків точно збігається з виплатою кур'єра (`payment.amount - SERVICE_FEE`).

### 2. Демо-режим кур'єра та Debug Clock (лише `dev`)
- Активний лише при `import.meta.env.DEV` на фронтенді та `APP_CONFIG__DEBUG_CLOCK_ENABLED=true` на бекенді:
  - Клік по карті миттєво телепортує кур'єра (`POST /couriers/me/location`).
  - `useAutoDrive` (швидкості `1×`–`10×`, із блокуванням від накладання інтервальних тіків) веде кур'єра по OSRM polyline і викликає зміну статусу на зупинках.
  - `DebugClockControls` дозволяє встановлювати фейковий час на сервері для тестування часових вікон.

### 3. CLI-скрипти

```bash
# Створення адміна
docker compose exec backend uv run --no-sync python -m actions.create_admin \
  --full-name "Admin" --phone "+380000000000" \
  --email "admin@courier.com" --password "admin123"

# Заповнення тестовими даними (без автопопуляції при старті)
docker compose exec backend uv run --no-sync python -m actions.populate_db \
  --users 150 --orders 500 --addresses 30 --seed 42
```

Доступні прапорці `populate_db`: `--users` (default `150`), `--addresses` (default `30`), `--orders` (default `500`), `--seed`, `--wipe`.

### 4. Автоматичні тести (`backend/tests/`)
Покрито через `pytest` + `pytest-asyncio` на окремій тестовій БД PostgreSQL (`courier_test`):
- `test_auth_and_security.py`: ліміт `bcrypt` 72 байти, async-хешування, блокування деактивованого адміна (`403`), захист від самодеактивації (`409`), обмеження `/users/check-phone`, вимкнений `/debug` у проді.
- `test_orders_payments_receipts.py`: точність `Cargo.volume Numeric(10, 3)`, збіг суми рядків квитанції для клієнта й виплати кур'єра, заборона `confirm`/`pay` для `cancelled` та `refund` для нескасованих замовлень, очищення маршруту при `cancel_order`.
- `test_routing_and_assignment.py`: `haversine_km`, перевірка початкового бортового завантаження в `RouteOptimizer`, спільне 2-годинне вікно для `pickup + delivery`, доставка після опівночі, зважене ранжування кандидатів (`0.5 / 0.4 / 0.1`) та нейтральний рейтинг для кур'єрів без відгуків.

---

## Міграції БД (Alembic)

| # | Дата | Ревізія | Назва / Опис |
|---|---|---|---|
| 1 | 2026-04-06 | `3559291aa6b6` | `init_schema` — початкова схема таблиць та enum |
| 2 | 2026-04-07 | `dd70e1bb94f2` | `rename_users_password_to_password_hash` |
| 3 | 2026-04-09 | `f0c496ce0b82` | `add_orders_is_confirmed_and_created_by` |
| 4 | 2026-04-09 | `393211fec026` | `review_per_author` (`UNIQUE(order_id, author_user_id)`) |
| 5 | 2026-04-09 | `a1b2c3d4e5f6` | `courier_flow_phase_1` (поля локації та доступності кур'єра) |
| 6 | 2026-04-10 | `b7e4d8f2a9c1` | `split_order_into_cargo_logistics` (`order_cargos` + `order_logistics`) |
| 7 | 2026-04-16 | `b2c3d4e5f601` | `users_is_active` |
| 8 | 2026-04-16 | `c3d4e5f60102` | `payments_refunded_at` |
| 9 | 2026-04-18 | `d1e2f3a4b5c6` | `time_window_and_route_stops` (`courier_route_stops`) |
| 10 | 2026-04-18 | `e2f3a4b5c6d7` | `drop_in_transit_status` |
| 11 | 2026-04-20 | `f3a4b5c6d7e8` | `triggers_procedure_indexes` (тригери рейтингу, валідація статусу, `sp_analytics_summary`) |
| 12 | 2026-04-24 | `a1b2c3d4e5f9` | `drop_couriers_is_active` |
| 13 | 2026-11-26 | `b2c3d4e5f6a0` | `volume_precision_constraints_indexes` (`Numeric(10,3)`, `CHECK`, індекси, оновлені тригери рейтингу) |
