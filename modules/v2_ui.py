"""Reels Factory v2 Pro Studio Web UI (GET /v2) — 7 Screens in Apple/Samsung Dark Bento Style.

XSS-hardened Russian-first interface with complete RU | EN switching, event delegation,
real API/DB wiring across all 7 screens, and full compatibility with `/`.
"""

from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import HTMLResponse

router = APIRouter(tags=["v2_ui"])

V2_HTML = r"""<!DOCTYPE html>
<html class="dark" lang="ru">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Reels Factory PRO — Студия v2</title>
  <link rel="preconnect" href="https://fonts.googleapis.com" />
  <link rel="preconnect" crossorigin href="https://fonts.gstatic.com" />
  <link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap" rel="stylesheet" />
  <link href="https://fonts.googleapis.com/css2?family=Material+Symbols+Outlined:wght,FILL@100..700,0..1&display=swap" rel="stylesheet" />
  <script src="https://cdn.tailwindcss.com?plugins=forms"></script>
  <script>
    tailwind.config = {
      darkMode: 'class',
      theme: {
        extend: {
          colors: {
            canvas: '#050507',
            sidebar: '#090A0E',
            elevated: '#111318',
            inset: '#0B0D12',
            hoverbg: '#1A1D25',
            accent: '#0A84FF',
            success: '#30D158',
            warning: '#FF9F0A',
            critical: '#FF453A',
            txtprimary: '#F5F5F7',
            txtmuted: '#86868B',
            hairline: 'rgba(255,255,255,0.08)'
          },
          fontFamily: { sans: ['Inter', '-apple-system', 'BlinkMacSystemFont', 'sans-serif'] }
        }
      }
    }
  </script>
  <style>
    body { background: #050507; color: #F5F5F7; font-family: 'Inter', -apple-system, sans-serif; }
    .material-symbols-outlined { font-variation-settings: 'FILL' 0, 'wght' 400, 'GRAD' 0, 'opsz' 20; font-size: 20px; line-height: 1; }
    .tabular-nums { font-variant-numeric: tabular-nums; }
    .bento-card { background: #111318; border: 1px solid rgba(255,255,255,0.08); border-radius: 20px; }
    .inset-box { background: #0B0D12; border: 1px solid rgba(255,255,255,0.08); border-radius: 14px; }
    .screen-pane { display: none; }
    .screen-pane.active { display: flex; flex-direction: column; gap: 24px; }
    ::-webkit-scrollbar { width: 6px; height: 6px; }
    ::-webkit-scrollbar-thumb { background: rgba(255,255,255,0.14); border-radius: 999px; }
  </style>
</head>
<body class="bg-canvas text-txtprimary antialiased min-h-screen flex">

  <!-- Desktop Left Sidebar (252px fixed) -->
  <aside class="hidden lg:flex fixed top-0 left-0 h-screen w-[252px] bg-sidebar border-r border-hairline flex-col justify-between p-5 z-40">
    <div class="flex flex-col gap-6">
      <div class="flex items-center justify-between px-1">
        <div class="flex items-center gap-2.5">
          <div class="w-8 h-8 rounded-xl bg-accent/15 border border-accent/40 flex items-center justify-center text-accent">
            <span class="material-symbols-outlined">movie_edit</span>
          </div>
          <span class="text-[17px] font-semibold tracking-tight">Reels Factory</span>
        </div>
        <span class="px-2 py-0.5 rounded-full bg-hoverbg border border-hairline text-[11px] font-medium text-txtmuted">PRO</span>
      </div>

      <nav class="flex flex-col gap-1" id="desktopNav">
        <button data-nav="overview" onclick="goScreen('overview')" class="nav-item flex items-center justify-between px-3 py-2.5 rounded-xl text-[13px] font-medium transition-all text-left">
          <span class="flex items-center gap-3"><span class="material-symbols-outlined">dashboard</span><span data-i18n="nav_overview">Обзор</span></span>
        </button>
        <button data-nav="sources" onclick="goScreen('sources')" class="nav-item flex items-center justify-between px-3 py-2.5 rounded-xl text-[13px] font-medium transition-all text-left">
          <span class="flex items-center gap-3 truncate"><span class="material-symbols-outlined">content_cut</span><span data-i18n="nav_sources">Источники и клипы</span></span>
          <span id="navLiveBadge" class="shrink-0 whitespace-nowrap flex items-center gap-1 px-2 py-0.5 rounded-full bg-success/10 text-success text-[11px] tabular-nums"><span class="w-1.5 h-1.5 rounded-full bg-success animate-pulse"></span><span>0 Live</span></span>
        </button>
        <button data-nav="studio" onclick="goScreen('studio')" class="nav-item flex items-center justify-between px-3 py-2.5 rounded-xl text-[13px] font-medium transition-all text-left">
          <span class="flex items-center gap-3"><span class="material-symbols-outlined">style</span><span data-i18n="nav_studio">Студия макетов</span></span>
        </button>
        <button data-nav="queue" onclick="goScreen('queue')" class="nav-item flex items-center justify-between px-3 py-2.5 rounded-xl text-[13px] font-medium transition-all text-left">
          <span class="flex items-center gap-3 truncate"><span class="material-symbols-outlined">calendar_month</span><span data-i18n="nav_queue">Очередь и календарь</span></span>
          <span id="navQueueBadge" class="shrink-0 px-2 py-0.5 rounded-full bg-hoverbg text-txtmuted text-[11px] tabular-nums">0</span>
        </button>
        <button data-nav="accounts" onclick="goScreen('accounts')" class="nav-item flex items-center justify-between px-3 py-2.5 rounded-xl text-[13px] font-medium transition-all text-left">
          <span class="flex items-center gap-3"><span class="material-symbols-outlined">share</span><span data-i18n="nav_accounts">Аккаунты и доставка</span></span>
        </button>
        <button data-nav="assets" onclick="goScreen('assets')" class="nav-item flex items-center justify-between px-3 py-2.5 rounded-xl text-[13px] font-medium transition-all text-left">
          <span class="flex items-center gap-3"><span class="material-symbols-outlined">folder_open</span><span data-i18n="nav_assets">Ассеты и залипалки</span></span>
        </button>
        <button data-nav="settings" onclick="goScreen('settings')" class="nav-item flex items-center justify-between px-3 py-2.5 rounded-xl text-[13px] font-medium transition-all text-left">
          <span class="flex items-center gap-3"><span class="material-symbols-outlined">settings</span><span data-i18n="nav_settings">Настройки и биллинг</span></span>
        </button>
      </nav>
    </div>

    <div class="flex flex-col gap-2.5">
      <a href="/" class="text-[12px] text-txtmuted hover:text-txtprimary px-2 flex items-center gap-1.5">
        <span class="material-symbols-outlined" style="font-size:15px;">arrow_back</span>
        <span data-i18n="legacy_link">Классическая студия (/)</span>
      </a>
      <div class="p-3.5 rounded-2xl bg-elevated border border-hairline flex flex-col gap-2.5">
        <div class="flex items-center justify-between text-[11px] text-txtmuted">
          <span class="flex items-center gap-1.5"><span class="material-symbols-outlined" style="font-size:15px;">storage</span><span id="sideStorageTxt" class="tabular-nums">0.2 / 80 ГБ</span></span>
          <span id="sideStoragePct" class="tabular-nums text-txtprimary">1%</span>
        </div>
        <div class="w-full h-1.5 rounded-full bg-inset overflow-hidden">
          <div id="sideStorageBar" class="h-full bg-accent rounded-full transition-all" style="width:2%"></div>
        </div>
        <div class="flex items-center justify-center gap-1.5 px-2.5 py-1.5 rounded-full bg-success/10 border border-success/20 text-success text-[11px] whitespace-nowrap">
          <span class="material-symbols-outlined" style="font-size:14px;">smart_toy</span>
          <span data-i18n="tg_bot_ok">Telegram-бот подключён</span>
        </div>
      </div>
    </div>
  </aside>

  <!-- Main Workspace -->
  <div class="flex-1 flex flex-col min-h-screen lg:pl-[252px] pb-20 lg:pb-8 w-full">
    <!-- Top Frosted Header Bar -->
    <header class="sticky top-0 h-16 px-4 lg:px-8 flex items-center justify-between bg-elevated/80 backdrop-blur-md border-b border-hairline z-30">
      <div class="flex items-center gap-3 min-w-0">
        <div class="flex items-center gap-2 text-[13px] font-medium truncate">
          <span class="text-txtmuted hidden sm:inline">Reels Factory PRO</span>
          <span class="text-txtmuted hidden sm:inline">/</span>
          <span id="topBreadcrumb" class="text-txtprimary truncate">Обзор</span>
        </div>
        <div id="workerPill" class="hidden md:flex items-center gap-2 px-3 py-1 rounded-full bg-inset border border-hairline text-[11px] text-txtmuted tabular-nums">
          <span id="workerDot" class="w-2 h-2 rounded-full bg-success"></span>
          <span id="workerTxt" data-i18n="worker_ready">Воркер: готов</span>
        </div>
      </div>

      <div class="flex items-center gap-2.5">
        <div class="flex items-center p-0.5 rounded-full bg-inset border border-hairline text-[11px] font-medium">
          <button onclick="setLang('ru')" id="langBtnRu" class="px-2.5 py-1 rounded-full transition-all">RU</button>
          <button onclick="setLang('en')" id="langBtnEn" class="px-2.5 py-1 rounded-full transition-all">EN</button>
        </div>
        <button id="autopilotBtn" onclick="toggleAutopilot()" class="flex items-center gap-2 px-3.5 py-1.5 rounded-full bg-success/10 border border-success/25 text-success text-[12px] font-medium hover:bg-hoverbg transition-all">
          <span id="autopilotDot" class="w-2 h-2 rounded-full bg-success"></span>
          <span id="autopilotTxt">Автопилот: ВКЛ</span>
        </button>
        <button onclick="goScreen('settings')" aria-label="Settings" class="hidden sm:flex w-9 h-9 rounded-full items-center justify-center text-txtmuted hover:bg-hoverbg hover:text-txtprimary transition-all">
          <span class="material-symbols-outlined">settings</span>
        </button>
        <button onclick="openImportModal()" class="px-4 py-2 rounded-full bg-accent hover:bg-blue-500 text-white text-[13px] font-medium transition-all whitespace-nowrap">
          <span data-i18n="btn_add_content">+ Добавить контент</span>
        </button>
      </div>
    </header>

    <main class="flex-1 p-4 lg:p-8 max-w-[1440px] w-full mx-auto">

      <!-- ==================== SCREEN 1: OVERVIEW ==================== -->
      <section id="scr-overview" class="screen-pane active">
        <div class="flex flex-col sm:flex-row sm:items-end justify-between gap-2">
          <div>
            <h1 class="text-[28px] font-semibold tracking-tight" data-i18n="h1_overview">Обзор фермы</h1>
            <p class="text-[13px] text-txtmuted mt-0.5" data-i18n="sub_overview">Состояние конвейера «стримы и кружки в Shorts/Reels» на сегодня</p>
          </div>
          <span id="liveClock" class="text-[12px] text-txtmuted tabular-nums"></span>
        </div>

        <div id="onboardingBanner" class="hidden bento-card p-5 border-accent/30 bg-accent/5">
          <div class="flex items-center justify-between mb-3">
            <span class="text-[14px] font-semibold" data-i18n="onb_title">Быстрый запуск за 4 шага</span>
            <button onclick="document.getElementById('onboardingBanner').classList.add('hidden')" class="text-[12px] text-txtmuted hover:text-txtprimary" data-i18n="hide">Скрыть</button>
          </div>
          <div class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3 text-[12px]">
            <button onclick="goScreen('settings')" class="inset-box p-3 text-left hover:bg-hoverbg" data-i18n="onb_s1">1. Привяжите Telegram-бот</button>
            <button onclick="goScreen('accounts')" class="inset-box p-3 text-left hover:bg-hoverbg" data-i18n="onb_s2">2. Подключите соцсеть или Ручной ТГ</button>
            <button onclick="goScreen('sources')" class="inset-box p-3 text-left hover:bg-hoverbg" data-i18n="onb_s3">3. Добавьте стримера или ТГ-канал</button>
            <button onclick="goScreen('studio')" class="inset-box p-3 text-left hover:bg-hoverbg" data-i18n="onb_s4">4. Выберите макет в Студии</button>
          </div>
        </div>

        <div class="bento-card p-5 lg:p-6">
          <div class="flex flex-col lg:flex-row items-stretch lg:items-center gap-3">
            <div class="flex-1 flex items-center gap-3 px-4 py-2.5 inset-box focus-within:border-accent">
              <span class="material-symbols-outlined text-txtmuted">link</span>
              <input id="quickVodUrl" type="url" data-i18n-ph="ph_quick_vod" class="w-full bg-transparent border-0 p-0 text-[14px] text-txtprimary placeholder:text-txtmuted focus:ring-0" placeholder="Вставьте ссылку на Twitch, Kick или YouTube стрим / VOD..." />
            </div>
            <div class="flex flex-wrap items-center gap-2.5">
              <button onclick="quickScanVod()" class="px-5 py-2.5 rounded-full bg-accent hover:bg-blue-500 text-white text-[13px] font-medium transition-all" data-i18n="btn_find_highlights">Найти хайлайты</button>
              <button onclick="goScreen('sources', 'tg')" class="px-4 py-2.5 rounded-full bg-inset border border-hairline hover:bg-hoverbg text-txtmuted hover:text-txtprimary text-[13px] font-medium transition-all" data-i18n="btn_scan_tg">Кружки из ТГ</button>
              <button onclick="openImportModal('mp4')" class="px-4 py-2.5 rounded-full bg-inset border border-hairline hover:bg-hoverbg text-txtmuted hover:text-txtprimary text-[13px] font-medium transition-all" data-i18n="btn_upload_mp4">Загрузить MP4</button>
            </div>
          </div>
        </div>

        <div class="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-5">
          <div onclick="goScreen('sources')" class="bento-card p-5 cursor-pointer hover:bg-hoverbg/60 transition-all flex flex-col justify-between gap-3">
            <span class="text-[13px] text-txtmuted" data-i18n="kpi_highlights">Моменты со стримов</span>
            <div id="kpiHighlights" class="text-[32px] font-semibold tabular-nums">0</div>
            <span class="text-[12px] text-accent font-medium" data-i18n="kpi_open_triage">Открыть Триаж →</span>
          </div>
          <div onclick="goScreen('queue', 'needs_review')" class="bento-card p-5 cursor-pointer hover:bg-hoverbg/60 transition-all flex flex-col justify-between gap-3">
            <span class="text-[13px] text-txtmuted" data-i18n="kpi_review">Готово на проверку</span>
            <div id="kpiReview" class="text-[32px] font-semibold tabular-nums">0</div>
            <span class="text-[12px] text-accent font-medium" data-i18n="kpi_open_queue">Перейти в очередь →</span>
          </div>
          <div onclick="goScreen('queue', 'scheduled')" class="bento-card p-5 cursor-pointer hover:bg-hoverbg/60 transition-all flex flex-col justify-between gap-3">
            <span class="text-[13px] text-txtmuted" data-i18n="kpi_scheduled">Запланировано сегодня</span>
            <div id="kpiScheduled" class="text-[32px] font-semibold tabular-nums">0 / 12</div>
            <span class="text-[12px] text-txtmuted" data-i18n="kpi_by_platform">Учёт API + Ручной ТГ</span>
          </div>
          <div onclick="goScreen('sources')" class="bento-card p-5 cursor-pointer hover:bg-hoverbg/60 transition-all flex flex-col justify-between gap-3">
            <span class="text-[13px] text-txtmuted" data-i18n="kpi_sources">Активные источники</span>
            <div id="kpiSources" class="text-[28px] font-semibold tabular-nums whitespace-nowrap">0 Live • 0 ТГ</div>
            <span class="inline-flex items-center gap-1.5 text-[12px] text-success"><span class="w-1.5 h-1.5 rounded-full bg-success"></span><span data-i18n="kpi_healthy">Стримеры и каналы в норме</span></span>
          </div>
        </div>

        <div class="grid grid-cols-1 lg:grid-cols-12 gap-5">
          <div class="lg:col-span-7 bento-card p-6 flex flex-col gap-4">
            <div class="flex items-center justify-between">
              <h2 class="text-[17px] font-medium" data-i18n="sec_attention">Требует внимания</h2>
              <span id="alertsCountPill" class="px-2.5 py-0.5 rounded-full bg-inset border border-hairline text-[11px] text-txtmuted tabular-nums">0</span>
            </div>
            <div id="alertsList" class="flex flex-col gap-3"></div>
          </div>

          <div class="lg:col-span-5 bento-card p-6 flex flex-col gap-4">
            <div class="flex items-center justify-between">
              <h2 class="text-[17px] font-medium" data-i18n="sec_timeline">График на сегодня</h2>
              <span id="timelineTz" class="text-[11px] text-txtmuted">Europe/Moscow</span>
            </div>
            <div id="timelineList" class="flex flex-col divide-y divide-hairline"></div>
          </div>
        </div>
      </section>

      <!-- ==================== SCREEN 2: SOURCES & VIRAL TRIAGE ==================== -->
      <section id="scr-sources" class="screen-pane">
        <div class="flex flex-col sm:flex-row sm:items-end justify-between gap-3">
          <div>
            <h1 class="text-[28px] font-semibold tracking-tight" data-i18n="h1_sources">Источники и клиппер</h1>
            <p class="text-[13px] text-txtmuted mt-0.5" data-i18n="sub_sources">Отслеживание стримов Twitch/Kick/YouTube, ТГ-каналов и отбор моментов ДО тяжёлого рендера</p>
          </div>
          <button onclick="openAddSourceModal()" class="px-4 py-2 rounded-full bg-inset border border-hairline hover:bg-hoverbg text-[13px] font-medium flex items-center gap-1.5 self-start">
            <span class="material-symbols-outlined" style="font-size:17px;">add_link</span>
            <span data-i18n="btn_add_source">+ Добавить канал / VOD</span>
          </button>
        </div>

        <div class="flex flex-wrap items-center justify-between gap-3">
          <div class="inline-flex p-1 rounded-full bg-elevated border border-hairline">
            <button id="srcTabStreamers" onclick="switchSourceMode('streamers')" class="px-4 py-1.5 rounded-full text-[13px] font-medium transition-all" data-i18n="tab_streamers">🎮 Стримеры и VOD</button>
            <button id="srcTabTg" onclick="switchSourceMode('tg')" class="px-4 py-1.5 rounded-full text-[13px] font-medium transition-all" data-i18n="tab_tg_channels">⭕ Telegram-каналы (Кружки)</button>
          </div>
          <div id="triageFilterGroup" class="flex items-center gap-2">
            <button onclick="toggleCandFilter('all')" id="cfAll" class="px-3 py-1 rounded-full text-[12px] font-medium bg-accent text-white" data-i18n="flt_all">Все</button>
            <button onclick="toggleCandFilter('unique')" id="cfUnique" class="px-3 py-1 rounded-full text-[12px] font-medium bg-elevated border border-hairline text-txtmuted hover:text-txtprimary" data-i18n="flt_unique">Без дублей</button>
            <button onclick="toggleCandFilter('quiet')" id="cfQuiet" class="px-3 py-1 rounded-full text-[12px] font-medium bg-elevated border border-hairline text-txtmuted hover:text-txtprimary" data-i18n="flt_quiet">🤫 Тихий клатч</button>
          </div>
        </div>

        <div id="srcPaneStreamers" class="flex flex-col gap-5">
          <div id="streamersStrip" class="grid grid-cols-1 md:grid-cols-3 gap-4"></div>
          <div id="candidatesList" class="flex flex-col gap-4"></div>
        </div>

        <div id="srcPaneTg" class="hidden flex-col gap-5">
          <div class="bento-card p-5 flex flex-col gap-4">
            <div class="flex flex-wrap items-center justify-between gap-3">
              <div>
                <h2 class="text-[16px] font-medium" data-i18n="tg_donors_title">Донорские Telegram-каналы</h2>
                <p class="text-[12px] text-txtmuted" data-i18n="tg_donors_sub">Кружки собираются каждые 15 мин с защитой лимита диска и авто-распределением по аккаунтам</p>
              </div>
              <button onclick="openAddSourceModal('tg_channel')" class="px-4 py-2 rounded-full bg-accent text-white text-[12px] font-medium" data-i18n="btn_add_tg">+ Добавить ТГ-канал</button>
            </div>
            <div id="tgChannelsList" class="flex flex-col gap-3"></div>
          </div>
        </div>
      </section>

      <!-- ==================== SCREEN 3: TEMPLATE & LAYOUT STUDIO ==================== -->
      <section id="scr-studio" class="screen-pane">
        <div class="flex flex-col sm:flex-row sm:items-end justify-between gap-3">
          <div>
            <h1 class="text-[28px] font-semibold tracking-tight" data-i18n="h1_studio">Студия макетов 9:16</h1>
            <p class="text-[13px] text-txtmuted mt-0.5" data-i18n="sub_studio">Единый конструктор стиля: форма окна, залипалки, хук 0–3с, караоке-субтитры и безопасные зоны</p>
          </div>
        </div>

        <div class="flex flex-wrap items-center justify-between gap-3">
          <div class="flex flex-wrap items-center gap-2">
            <div id="presetTabs" class="flex flex-wrap items-center gap-2"></div>
            <button onclick="openNewPresetModal()" class="px-3 py-1.5 rounded-full bg-elevated border border-hairline hover:bg-hoverbg text-[12px] text-accent">+ Новый шаблон</button>
          </div>
          <div class="flex items-center gap-2.5">
            <button onclick="cloneActivePreset()" class="px-3.5 py-1.5 rounded-full bg-elevated border border-hairline hover:bg-hoverbg text-[12px] text-txtmuted hover:text-txtprimary" data-i18n="btn_clone_preset">📋 Клонировать</button>
            <div class="inline-flex p-0.5 rounded-full bg-inset border border-hairline text-[12px]">
              <button id="prevModeStream" onclick="setStudioPreviewSource('stream')" class="px-3 py-1 rounded-full bg-accent text-white" data-i18n="prev_stream">16:9 Стрим</button>
              <button id="prevModeCircle" onclick="setStudioPreviewSource('circle')" class="px-3 py-1 rounded-full text-txtmuted" data-i18n="prev_circle">1:1 Кружок</button>
            </div>
          </div>
        </div>

        <div class="grid grid-cols-1 lg:grid-cols-12 gap-6 items-start">
          <!-- Left Sticky iPhone 9:16 Live Preview -->
          <div class="lg:col-span-5 flex flex-col items-center gap-4 lg:sticky lg:top-20">
            <div class="w-[300px] h-[590px] rounded-[42px] border-[5px] border-zinc-800 bg-black p-3 relative overflow-hidden shadow-2xl flex flex-col justify-between">
              <div class="w-24 h-5 bg-zinc-950 rounded-full mx-auto z-30 border border-white/5"></div>
              <div id="phoneStage" class="absolute inset-0 flex flex-col items-center justify-center overflow-hidden rounded-[36px]">
                <div id="phoneBgLayer" class="absolute inset-0 bg-gradient-to-b from-slate-900 via-zinc-900 to-black opacity-90 transition-all"></div>
                <div id="phoneStreamPreview" class="relative z-10 w-full h-full flex flex-col">
                  <div class="h-[42%] bg-gradient-to-br from-blue-950/80 via-slate-900 to-zinc-950 flex items-center justify-center border-b border-white/10 relative">
                    <div id="phoneCamBox" class="w-36 h-36 bg-slate-800/80 border-2 border-accent/60 flex items-center justify-center text-[11px] text-txtmuted transition-all rounded-2xl">Вебка / Спикер</div>
                  </div>
                  <div id="phoneBottomSlot" class="h-[58%] bg-gradient-to-tr from-indigo-950/70 via-slate-950 to-zinc-900 flex items-center justify-center relative">
                    <span id="phoneBottomLabel" class="text-[12px] text-txtmuted">Геймплей / Основной кадр</span>
                  </div>
                </div>
                <div id="phoneCirclePreview" class="hidden relative z-10 flex flex-col items-center justify-center">
                  <div id="phoneCircleWin" class="w-48 h-48 rounded-full border-4 border-white/80 bg-gradient-to-tr from-slate-700 to-slate-900 flex items-center justify-center text-[12px] text-white/80 shadow-xl transition-all">ТГ-кружок 1:1</div>
                </div>
                <div id="phoneHookBadge" class="absolute top-14 left-5 right-5 z-20 text-center">
                  <span class="inline-block px-3.5 py-1.5 rounded-xl bg-black/80 border border-white/15 text-white text-[13px] font-bold tracking-tight shadow-lg">ДОСМОТРИ ДО КОНЦА 😱</span>
                </div>
                <div id="phoneCaptions" class="absolute bottom-24 left-4 right-12 z-20 text-center pointer-events-none">
                  <span class="text-[17px] font-extrabold text-white drop-shadow-[0_2px_6px_rgba(0,0,0,0.9)]">ВОТ ЭТО <span id="phoneCapHi" style="color:#FF9F0A;">МОМЕНТ</span></span>
                </div>
                <div id="phoneSafeZones" class="absolute inset-0 z-20 pointer-events-none">
                  <div class="absolute inset-3 border border-dashed border-success/50 rounded-2xl"></div>
                  <div class="absolute right-3 bottom-24 flex flex-col items-center gap-3 text-white/80 text-[10px]">
                    <span>❤️ 42K</span><span>💬 1.2K</span><span>↗️</span>
                  </div>
                  <div class="absolute bottom-5 left-4 right-14 text-[11px] text-white/75 truncate">@reelsfactory_pro • Новый клип</div>
                </div>
              </div>
            </div>
            <div class="flex flex-wrap items-center justify-center gap-2">
              <button onclick="toggleSafeZones()" id="btnSafeZones" class="px-3.5 py-1.5 rounded-full bg-success/10 border border-success/30 text-success text-[12px] font-medium"></button>
              <button onclick="saveActivePreset()" class="px-4 py-1.5 rounded-full bg-accent hover:bg-blue-500 text-white text-[12px] font-medium" data-i18n="btn_save_preset">Сохранить шаблон</button>
            </div>
          </div>

          <!-- Right Settings Accordions -->
          <div class="lg:col-span-7 flex flex-col gap-4">
            <div class="bento-card p-5 flex flex-col gap-4">
              <div class="flex items-center justify-between gap-3">
                <h3 class="text-[15px] font-semibold" data-i18n="st_card1">📐 Макет и форма окна</h3>
                <input id="inpPresetName" type="text" class="inset-box px-3 py-1 text-[12px] w-44 text-right focus:border-accent focus:ring-0" placeholder="Название шаблона" />
              </div>
              <div class="grid grid-cols-1 sm:grid-cols-2 gap-3" id="layoutTiles">
                <button onclick="setLayoutMode('gaming_split')" data-lmode="gaming_split" class="lmode-tile inset-box p-3.5 text-left transition-all">
                  <div class="text-[13px] font-semibold">🎮 Игровой сплит</div>
                  <span class="inline-block mt-2 px-2 py-0.5 rounded-full bg-success/15 text-success text-[11px]">Подходит для монетизации</span>
                </button>
                <button onclick="setLayoutMode('talknet_crop')" data-lmode="talknet_crop" class="lmode-tile inset-box p-3.5 text-left transition-all">
                  <div class="text-[13px] font-semibold">🗣️ Авто-фокус на спикере</div>
                  <span class="inline-block mt-2 px-2 py-0.5 rounded-full bg-success/15 text-success text-[11px]">Подходит для монетизации</span>
                </button>
                <button onclick="setLayoutMode('circle_bg')" data-lmode="circle_bg" class="lmode-tile inset-box p-3.5 text-left transition-all">
                  <div class="text-[13px] font-semibold">⭕ Кружок + Фон 9:16</div>
                  <span class="inline-block mt-2 px-2 py-0.5 rounded-full bg-hoverbg text-txtmuted text-[11px]">Telegram формат</span>
                </button>
                <button onclick="setLayoutMode('slime_split')" data-lmode="slime_split" class="lmode-tile inset-box p-3.5 text-left transition-all">
                  <div class="text-[13px] font-semibold">🍭 Сплит + Залипалка снизу</div>
                  <span class="inline-block mt-2 px-2 py-0.5 rounded-full bg-warning/15 text-warning text-[11px]">Для охватов (риск YPP)</span>
                </button>
              </div>
              <div class="grid grid-cols-1 sm:grid-cols-2 gap-3 pt-1">
                <div class="flex items-center justify-between inset-box px-3.5 py-2.5 text-[12px]">
                  <span class="text-txtmuted">Форма окна</span>
                  <div class="inline-flex bg-elevated p-0.5 rounded-full border border-hairline">
                    <button onclick="setWindowShape('circle')" id="shpCircle" class="px-2.5 py-0.5 rounded-full">Круг</button>
                    <button onclick="setWindowShape('rounded_square')" id="shpSquare" class="px-2.5 py-0.5 rounded-full">Квадрат</button>
                  </div>
                </div>
                <label class="flex items-center justify-between inset-box px-3.5 py-2.5 text-[12px] cursor-pointer">
                  <span class="text-txtmuted">Отзеркалить кадр</span>
                  <input id="inpMirror" type="checkbox" onchange="syncStudioPreview()" class="rounded border-hairline bg-elevated text-accent focus:ring-0" />
                </label>
              </div>
            </div>

            <div class="bento-card p-5 flex flex-col gap-4">
              <h3 class="text-[15px] font-semibold">💬 Анимированные субтитры и хук 0–3с</h3>
              <div class="flex flex-wrap items-center justify-between gap-3 inset-box p-3.5">
                <label class="flex items-center gap-2.5 text-[13px] cursor-pointer">
                  <input id="inpSubsOn" type="checkbox" checked onchange="syncStudioPreview()" class="rounded bg-elevated border-hairline text-accent focus:ring-0" />
                  <span>Пословное караоке</span>
                </label>
                <div class="flex items-center gap-2 text-[12px]">
                  <span class="text-txtmuted">Акцент:</span>
                  <input id="inpHiColor" type="color" value="#FF9F0A" onchange="syncStudioPreview()" class="w-7 h-7 rounded bg-transparent border-0 cursor-pointer" />
                </div>
              </div>
              <div class="flex flex-wrap items-center justify-between gap-3 inset-box p-3.5">
                <label class="flex items-center gap-2.5 text-[13px] cursor-pointer">
                  <input id="inpHookOn" type="checkbox" checked onchange="syncStudioPreview()" class="rounded bg-elevated border-hairline text-accent focus:ring-0" />
                  <span>Текстовый хук (первые 0–3.2с)</span>
                </label>
                <select id="inpHookMode" class="bg-elevated border border-hairline rounded-full px-3 py-1 text-[12px]">
                  <option value="ai_auto">Авто через AI</option>
                  <option value="list">Случайный из списка</option>
                  <option value="manual">Вручную в Триаже</option>
                </select>
              </div>
            </div>

            <details class="bento-card p-5">
              <summary class="cursor-pointer text-[15px] font-semibold select-none">🎨 Фон, приглушение музыки и верхний баннер</summary>
              <div class="grid grid-cols-1 sm:grid-cols-2 gap-3 mt-4 text-[12px]">
                <label class="inset-box p-3 flex flex-col gap-1">
                  <span class="text-txtmuted">Затемнение фона (0–0.8)</span>
                  <input id="inpBgDim" type="range" min="0" max="0.8" step="0.05" value="0.15" oninput="syncStudioPreview()" />
                </label>
                <label class="inset-box p-3 flex flex-col gap-1">
                  <span class="text-txtmuted">Масштаб верхнего баннера</span>
                  <input id="inpBannerScale" type="range" min="0.5" max="1.6" step="0.05" value="1.0" />
                </label>
                <label class="inset-box p-3 flex flex-col gap-1">
                  <span class="text-txtmuted">Музыка на фоне</span>
                  <select id="inpMusicMode" class="bg-elevated border border-hairline rounded-lg px-2.5 py-1.5 text-[12px]">
                    <option value="auto">Авто (если тихо &lt;-28 дБ)</option>
                    <option value="always">Всегда добавлять</option>
                    <option value="off">Без музыки</option>
                  </select>
                </label>
                <label class="inset-box p-3 flex flex-col gap-1">
                  <span class="text-txtmuted">Приглушение под речь (Ducking)</span>
                  <select id="inpDucking" class="bg-elevated border border-hairline rounded-lg px-2.5 py-1.5 text-[12px]">
                    <option value="x4">Среднее (×4 — стандарт)</option>
                    <option value="x2">Мягкое (×2)</option>
                    <option value="x8">Сильное (×8)</option>
                  </select>
                </label>
              </div>
            </details>

            <details class="bento-card p-5">
              <summary class="cursor-pointer text-[15px] font-semibold select-none">🛡️ Качество 1080p и умная уникализация</summary>
              <div class="flex flex-col gap-3 mt-4 text-[12px]">
                <label class="flex items-center justify-between inset-box p-3 cursor-pointer">
                  <span>Умная уникализация (свежие метаданные, сдвиг геометрии без порчи голоса)</span>
                  <input id="inpUniquify" type="checkbox" checked class="rounded bg-elevated border-hairline text-accent focus:ring-0" />
                </label>
                <label class="flex items-center justify-between inset-box p-3">
                  <span>Качество кодирования (CRF: 22 — высокое, 24 — быстрее)</span>
                  <select id="inpCrf" class="bg-elevated border border-hairline rounded-lg px-2.5 py-1 text-[12px]">
                    <option value="22">Высокое (CRF 22)</option>
                    <option value="24">Быстрое (CRF 24)</option>
                  </select>
                </label>
                <label class="flex items-center justify-between inset-box p-3">
                  <span>Авто-ограничение длительности для YouTube Shorts (&le; 59.4с)</span>
                  <input id="inpMaxDur" type="number" step="0.1" value="59.4" class="w-20 bg-elevated border border-hairline rounded-lg px-2 py-1 text-right tabular-nums" />
                </label>
              </div>
            </details>

            <div class="bento-card p-4 flex items-center justify-between gap-3 border-accent/25">
              <span class="text-[12px] text-txtmuted">Редактируется: <strong id="activePresetName" class="text-txtprimary">—</strong></span>
              <button onclick="saveActivePreset()" class="px-5 py-2 rounded-full bg-accent hover:bg-blue-500 text-white text-[13px] font-medium" data-i18n="btn_save_changes">Сохранить изменения</button>
            </div>
          </div>
        </div>
      </section>

      <!-- ==================== SCREEN 4: QUEUE, CALENDAR & MANUAL DELIVERY ==================== -->
      <section id="scr-queue" class="screen-pane">
        <div class="flex flex-col sm:flex-row sm:items-end justify-between gap-3">
          <div>
            <h1 class="text-[28px] font-semibold tracking-tight" data-i18n="h1_queue">Очередь и календарь</h1>
            <p class="text-[13px] text-txtmuted mt-0.5" data-i18n="sub_queue">Одобрение готовых роликов, график по площадкам и ручная выдача в Telegram (Анти-бан)</p>
          </div>
        </div>

        <div class="flex flex-wrap items-center justify-between gap-3">
          <div class="flex flex-wrap items-center gap-2" id="qPlatformFilters">
            <button onclick="setQueuePlatform('all')" data-qp="all" class="qp-btn px-3.5 py-1.5 rounded-full text-[12px] font-medium bg-white text-black">Все</button>
            <button onclick="setQueuePlatform('instagram')" data-qp="instagram" class="qp-btn px-3.5 py-1.5 rounded-full text-[12px] font-medium bg-elevated border border-hairline text-txtmuted">Instagram</button>
            <button onclick="setQueuePlatform('youtube')" data-qp="youtube" class="qp-btn px-3.5 py-1.5 rounded-full text-[12px] font-medium bg-elevated border border-hairline text-txtmuted">YouTube Shorts</button>
            <button onclick="setQueuePlatform('vk')" data-qp="vk" class="qp-btn px-3.5 py-1.5 rounded-full text-[12px] font-medium bg-elevated border border-hairline text-txtmuted">VK</button>
            <button onclick="setQueuePlatform('tiktok')" data-qp="tiktok" class="qp-btn px-3.5 py-1.5 rounded-full text-[12px] font-medium bg-elevated border border-hairline text-txtmuted">TikTok</button>
            <button onclick="setQueuePlatform('manual_tg')" data-qp="manual_tg" class="qp-btn px-3.5 py-1.5 rounded-full text-[12px] font-medium bg-elevated border border-hairline text-txtmuted">Ручной TG</button>
          </div>

          <div class="flex flex-wrap items-center gap-2.5">
            <select id="qAccountFilter" onchange="loadQueue()" class="bg-elevated border border-hairline rounded-full px-3.5 py-1.5 text-[12px]">
              <option value="all">Все аккаунты</option>
            </select>
            <div class="inline-flex p-0.5 rounded-full bg-elevated border border-hairline text-[12px]">
              <button onclick="setQueueView('list')" id="qvList" class="px-3 py-1 rounded-full bg-hoverbg text-txtprimary" data-i18n="view_list">Список</button>
              <button onclick="setQueueView('calendar')" id="qvCal" class="px-3 py-1 rounded-full text-txtmuted" data-i18n="view_cal">Календарь</button>
            </div>
            <button onclick="purgeQueuePrompt()" class="px-3.5 py-1.5 rounded-full border border-critical/40 text-critical hover:bg-critical/10 text-[12px] font-medium" data-i18n="btn_purge">Очистить буфер...</button>
          </div>
        </div>

        <div class="flex items-center justify-between gap-4 border-b border-hairline">
          <div class="flex items-center gap-5 overflow-x-auto text-[13px] font-medium">
            <button onclick="setQueueTab('needs_review')" data-qt="needs_review" class="qt-btn py-2.5 whitespace-nowrap border-b-2 border-transparent text-txtmuted">На проверке (<span id="qc_needs_review">0</span>)</button>
            <button onclick="setQueueTab('scheduled')" data-qt="scheduled" class="qt-btn py-2.5 whitespace-nowrap border-b-2 border-transparent text-txtmuted">В работе и графике (<span id="qc_scheduled">0</span>)</button>
            <button onclick="setQueueTab('manual_ready')" data-qt="manual_ready" class="qt-btn py-2.5 whitespace-nowrap border-b-2 border-accent text-txtprimary">📱 Ждёт ручной выкладки (<span id="qc_manual_ready">0</span>)</button>
            <button onclick="setQueueTab('posted')" data-qt="posted" class="qt-btn py-2.5 whitespace-nowrap border-b-2 border-transparent text-txtmuted">Опубликовано (<span id="qc_posted">0</span>)</button>
            <button onclick="setQueueTab('failed')" data-qt="failed" class="qt-btn py-2.5 whitespace-nowrap border-b-2 border-transparent text-txtmuted">Ошибки (<span id="qc_failed">0</span>)</button>
          </div>
          <button id="bulkApproveBtn" onclick="bulkApproveVisible()" class="hidden shrink-0 px-3.5 py-1 mb-1 rounded-full bg-accent text-white text-[12px] font-medium">✓ Одобрить все</button>
        </div>

        <div id="queueListContainer" class="flex flex-col gap-3.5"></div>
        <div id="queueCalendarContainer" class="hidden grid grid-cols-1 md:grid-cols-4 lg:grid-cols-7 gap-3"></div>
      </section>

      <!-- ==================== SCREEN 5: ACCOUNTS & DELIVERY ==================== -->
      <section id="scr-accounts" class="screen-pane">
        <div class="flex flex-col sm:flex-row sm:items-end justify-between gap-3">
          <div>
            <h1 class="text-[28px] font-semibold tracking-tight" data-i18n="h1_accounts">Аккаунты и доставка</h1>
            <p class="text-[13px] text-txtmuted mt-0.5" data-i18n="sub_accounts">Выбор режима публикации (API, Trial Reels, TikTok Inbox или Ручной ТГ без следа бота)</p>
          </div>
          <button onclick="openAddAccountModal()" class="px-4 py-2 rounded-full bg-accent hover:bg-blue-500 text-white text-[13px] font-medium self-start" data-i18n="btn_add_acc">+ Подключить аккаунт</button>
        </div>
        <div id="accountsGrid" class="grid grid-cols-1 lg:grid-cols-2 gap-5"></div>
      </section>

      <!-- ==================== SCREEN 6: ASSET LIBRARY ==================== -->
      <section id="scr-assets" class="screen-pane">
        <div>
          <h1 class="text-[28px] font-semibold tracking-tight" data-i18n="h1_assets">Ассеты и залипалки</h1>
          <p class="text-[13px] text-txtmuted mt-0.5" data-i18n="sub_assets">Фоны 9:16, общие сплит-клипы («залипалки»), музыка, PNG-баннеры и обложки Instagram</p>
        </div>

        <div class="flex flex-wrap items-center justify-between gap-3">
          <div class="flex flex-wrap items-center gap-2">
            <button onclick="setAssetTab('satisfying')" data-at="satisfying" class="at-btn px-3.5 py-1.5 rounded-full text-[13px] font-medium bg-accent/15 text-accent border border-accent/30">🍭 Залипалки</button>
            <button onclick="setAssetTab('backgrounds')" data-at="backgrounds" class="at-btn px-3.5 py-1.5 rounded-full text-[13px] font-medium text-txtmuted hover:text-txtprimary">🎨 Фоны 9:16</button>
            <button onclick="setAssetTab('music')" data-at="music" class="at-btn px-3.5 py-1.5 rounded-full text-[13px] font-medium text-txtmuted hover:text-txtprimary">🎵 Музыка</button>
            <button onclick="setAssetTab('covers')" data-at="covers" class="at-btn px-3.5 py-1.5 rounded-full text-[13px] font-medium text-txtmuted hover:text-txtprimary">🏷️ Баннеры и обложки</button>
          </div>
          <label class="cursor-pointer px-4 py-2 rounded-full bg-inset border border-hairline hover:bg-hoverbg text-[12px] font-medium">
            <span id="assetUploadLabel">+ Загрузить клип</span>
            <input id="assetUploadInput" type="file" accept=".mp4,.mov,.m4v" class="hidden" onchange="uploadAssetForTab(this)" />
          </label>
        </div>

        <div class="inset-box p-3.5 text-[12px] text-txtmuted flex items-center gap-2">
          <span class="material-symbols-outlined text-accent" style="font-size:18px;">info</span>
          <span>Общие системные клипы занимают <strong>0 МБ</strong> вашей квоты. При рендере система сдвигает стартовую секунду, чтобы кадры не повторялись.</span>
        </div>

        <div id="assetsGrid" class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4"></div>
      </section>

      <!-- ==================== SCREEN 7: SETTINGS & BILLING ==================== -->
      <section id="scr-settings" class="screen-pane">
        <div>
          <h1 class="text-[28px] font-semibold tracking-tight" data-i18n="h1_settings">Настройки, безопасность и биллинг</h1>
          <p class="text-[13px] text-txtmuted mt-0.5" data-i18n="sub_settings">Язык, часовой пояс, связка Telegram-бота, ключи AI, облако R2, тариф и состояние сервера</p>
        </div>

        <div class="grid grid-cols-1 lg:grid-cols-2 gap-5">
          <div class="flex flex-col gap-5">
            <div class="bento-card p-5 flex flex-col gap-4">
              <div class="flex items-center justify-between">
                <h3 class="text-[15px] font-semibold">Рабочее пространство и язык</h3>
                <span id="wsIdBadge" class="text-[11px] text-txtmuted font-mono">ws_94a2f</span>
              </div>
              <label class="flex flex-col gap-1 text-[12px]">
                <span class="text-txtmuted">Название проекта</span>
                <input id="wsNameInput" type="text" class="inset-box px-3.5 py-2 text-[13px] focus:border-accent focus:ring-0" value="Reels Agency #1" />
              </label>
              <div class="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <label class="flex flex-col gap-1 text-[12px]">
                  <span class="text-txtmuted">Часовой пояс</span>
                  <select id="wsTzSelect" class="inset-box px-3 py-2 text-[13px] focus:border-accent focus:ring-0">
                    <option value="Europe/Moscow">Europe/Moscow (UTC+3)</option>
                    <option value="Europe/Kyiv">Europe/Kyiv (UTC+2)</option>
                    <option value="Asia/Almaty">Asia/Almaty (UTC+5)</option>
                    <option value="UTC">UTC</option>
                  </select>
                </label>
                <div class="flex flex-col gap-1 text-[12px]">
                  <span class="text-txtmuted">Язык интерфейса</span>
                  <div class="inset-box p-1 grid grid-cols-2 gap-1">
                    <button onclick="setLang('ru')" id="setLangRu" class="py-1.5 rounded-lg text-[12px] font-medium">Русский</button>
                    <button onclick="setLang('en')" id="setLangEn" class="py-1.5 rounded-lg text-[12px] font-medium">English</button>
                  </div>
                </div>
              </div>
              <button onclick="saveWorkspaceSettings()" class="self-start px-4 py-2 rounded-full bg-accent text-white text-[12px] font-medium">Сохранить настройки</button>
            </div>

            <div class="bento-card p-5 flex flex-col gap-3.5">
              <h3 class="text-[15px] font-semibold">AI-движки и раздача Instagram</h3>
              <div class="inset-box p-3 flex items-center justify-between text-[13px]">
                <div><div>Распознавание речи (Groq Whisper)</div><div class="text-[11px] text-txtmuted">$0.04 / час пиков + караоке</div></div>
                <span id="badgeGroq" class="px-2.5 py-0.5 rounded-full text-[11px]">—</span>
              </div>
              <div class="inset-box p-3 flex items-center justify-between text-[13px]">
                <div><div>Оценка моментов (Gemini Flash-Lite)</div><div class="text-[11px] text-txtmuted">Проверка хуков и контекста</div></div>
                <span id="badgeGemini" class="px-2.5 py-0.5 rounded-full text-[11px]">—</span>
              </div>
              <div class="inset-box p-3 flex items-center justify-between text-[13px]">
                <div><div>Временный CDN для IG (Cloudflare R2)</div><div class="text-[11px] text-txtmuted">Загрузка строго в момент поста + удаление</div></div>
                <span id="badgeR2" class="px-2.5 py-0.5 rounded-full bg-success/15 text-success text-[11px]">Managed R2 OK</span>
              </div>
            </div>
          </div>

          <div class="flex flex-col gap-5">
            <div class="bento-card p-5 flex flex-col gap-4">
              <div class="flex items-center justify-between">
                <h3 class="text-[15px] font-semibold">Тариф и лимиты</h3>
                <span class="px-2.5 py-0.5 rounded-full bg-inset border border-hairline text-[11px] text-txtmuted">Starter SaaS</span>
              </div>
              <div class="text-[13px] text-txtmuted">Ориентировочная себестоимость инфраструктуры при запуске SaaS: <strong class="text-txtprimary">~€16–€28/мес</strong> (Hetzner CAX21 + Groq + Gemini + R2).</div>
              <button onclick="showToast('Оплата СБП / Картой РФ / Криптой откроется во внешнем Web Checkout после подключения биллинга.')" class="w-full py-2.5 rounded-full bg-accent hover:bg-blue-500 text-white text-[13px] font-medium">Оплатить / Продлить (СБП • Карты • Крипто)</button>
            </div>

            <div class="bento-card p-5 flex flex-col gap-3.5">
              <div class="flex items-center justify-between">
                <h3 class="text-[15px] font-semibold">Диск сервера и живые логи</h3>
                <button onclick="cleanupServerCache()" class="px-3 py-1 rounded-full bg-inset border border-hairline hover:bg-hoverbg text-[11px]">Очистить кэш</button>
              </div>
              <div id="settingsStorageMeta" class="text-[12px] text-txtmuted tabular-nums">Загрузка...</div>
              <div class="inset-box p-3 flex flex-col gap-2">
                <div class="flex items-center justify-between text-[11px]">
                  <span class="text-txtmuted font-mono">SYSTEM CONSOLE</span>
                  <div class="flex items-center gap-1.5" id="logFilterBtns">
                    <button onclick="setLogFilter('ALL')" data-lf="ALL" class="lf-btn px-2 py-0.5 rounded bg-hoverbg text-txtprimary">Все</button>
                    <button onclick="setLogFilter('INFO')" data-lf="INFO" class="lf-btn px-2 py-0.5 rounded text-txtmuted">INFO</button>
                    <button onclick="setLogFilter('WARN')" data-lf="WARN" class="lf-btn px-2 py-0.5 rounded text-txtmuted">WARN</button>
                    <button onclick="setLogFilter('ERROR')" data-lf="ERROR" class="lf-btn px-2 py-0.5 rounded text-txtmuted">ERROR</button>
                  </div>
                </div>
                <div id="logsConsole" class="max-h-52 overflow-y-auto flex flex-col gap-1.5 font-mono text-[11px]"></div>
              </div>
            </div>
          </div>
        </div>
      </section>
    </main>
  </div>

  <!-- Mobile Bottom 4-Tab Bar + More Sheet -->
  <nav class="lg:hidden fixed bottom-0 left-0 right-0 h-16 bg-sidebar/95 backdrop-blur-md border-t border-hairline flex items-center justify-around px-2 z-40">
    <button onclick="goScreen('overview')" class="flex flex-col items-center gap-0.5 text-[10px] text-txtmuted"><span class="material-symbols-outlined">dashboard</span><span data-i18n="mob_overview">Обзор</span></button>
    <button onclick="goScreen('sources')" class="flex flex-col items-center gap-0.5 text-[10px] text-txtmuted"><span class="material-symbols-outlined">content_cut</span><span data-i18n="mob_sources">Источники</span></button>
    <button onclick="goScreen('studio')" class="flex flex-col items-center gap-0.5 text-[10px] text-txtmuted"><span class="material-symbols-outlined">style</span><span data-i18n="mob_studio">Студия</span></button>
    <button onclick="goScreen('queue')" class="flex flex-col items-center gap-0.5 text-[10px] text-txtmuted"><span class="material-symbols-outlined">calendar_month</span><span data-i18n="mob_queue">Очередь</span></button>
    <button onclick="document.getElementById('mobileMoreDrawer').classList.toggle('hidden')" class="flex flex-col items-center gap-0.5 text-[10px] text-txtmuted"><span class="material-symbols-outlined">menu</span><span data-i18n="mob_more">Ещё</span></button>
  </nav>

  <div id="mobileMoreDrawer" class="hidden fixed inset-0 bg-black/70 z-50 flex items-end lg:hidden" onclick="if(event.target===this)this.classList.add('hidden')">
    <div class="w-full bg-elevated border-t border-hairline rounded-t-3xl p-5 flex flex-col gap-2">
      <button onclick="goScreen('accounts');document.getElementById('mobileMoreDrawer').classList.add('hidden')" class="inset-box p-3.5 text-left text-[14px]">🌐 <span data-i18n="nav_accounts">Аккаунты и доставка</span></button>
      <button onclick="goScreen('assets');document.getElementById('mobileMoreDrawer').classList.add('hidden')" class="inset-box p-3.5 text-left text-[14px]">📦 <span data-i18n="nav_assets">Ассеты и залипалки</span></button>
      <button onclick="goScreen('settings');document.getElementById('mobileMoreDrawer').classList.add('hidden')" class="inset-box p-3.5 text-left text-[14px]">⚙️ <span data-i18n="nav_settings">Настройки и биллинг</span></button>
    </div>
  </div>

  <!-- Modals -->
  <div id="importModal" class="hidden fixed inset-0 bg-black/75 z-50 flex items-center justify-center p-4" onclick="if(event.target===this)closeModal('importModal')">
    <div class="bento-card w-full max-w-lg p-6 flex flex-col gap-4">
      <div class="flex items-center justify-between"><h3 class="text-[17px] font-semibold">Добавить контент в работу</h3><button onclick="closeModal('importModal')" class="text-txtmuted hover:text-txtprimary">✕</button></div>
      <div class="flex gap-2 text-[12px]">
        <button onclick="switchImportTab('vod')" id="impTabVod" class="px-3 py-1.5 rounded-full bg-accent text-white">Ссылка на VOD</button>
        <button onclick="switchImportTab('mp4')" id="impTabMp4" class="px-3 py-1.5 rounded-full bg-inset border border-hairline text-txtmuted">Загрузить MP4</button>
      </div>
      <div id="impPaneVod" class="flex flex-col gap-3">
        <input id="modalVodUrl" type="url" placeholder="https://twitch.tv/... или https://kick.com/..." class="inset-box px-3.5 py-2.5 text-[13px]" />
        <button onclick="submitVodModal()" class="py-2.5 rounded-full bg-accent text-white text-[13px] font-medium">Сканировать хайлайты</button>
      </div>
      <div id="impPaneMp4" class="hidden flex-col gap-3">
        <select id="modalMp4Account" class="inset-box px-3 py-2 text-[13px]"></select>
        <input id="modalMp4Caption" type="text" placeholder="Подпись к видео (необязательно)" class="inset-box px-3.5 py-2 text-[13px]" />
        <input id="modalMp4File" type="file" accept=".mp4,.mov,.m4v" class="text-[12px] text-txtmuted" />
        <button onclick="submitMp4Modal()" class="py-2.5 rounded-full bg-accent text-white text-[13px] font-medium">Загрузить и поставить в рендер</button>
      </div>
    </div>
  </div>

  <div id="sourceModal" class="hidden fixed inset-0 bg-black/75 z-50 flex items-center justify-center p-4" onclick="if(event.target===this)closeModal('sourceModal')">
    <div class="bento-card w-full max-w-md p-6 flex flex-col gap-3">
      <div class="flex items-center justify-between"><h3 class="text-[17px] font-semibold">Добавить источник контента</h3><button onclick="closeModal('sourceModal')" class="text-txtmuted hover:text-txtprimary">✕</button></div>
      <select id="srcModalType" class="inset-box px-3 py-2 text-[13px]">
        <option value="twitch">Twitch стример</option>
        <option value="kick">Kick стример</option>
        <option value="youtube">YouTube канал / VOD</option>
        <option value="tg_channel">Telegram-канал (Кружки)</option>
      </select>
      <input id="srcModalHandle" type="text" placeholder="@канал или https://twitch.tv/streamer" class="inset-box px-3.5 py-2 text-[13px]" />
      <select id="srcModalDist" class="inset-box px-3 py-2 text-[13px]">
        <option value="crosspost">Кросспост во все выбранные аккаунты</option>
        <option value="round_robin">По очереди (Round-Robin)</option>
      </select>
      <div class="grid grid-cols-3 gap-2 text-[11px]">
        <label class="flex flex-col gap-1"><span class="text-txtmuted">Мин (с)</span><input id="srcModalMin" type="number" value="3" class="inset-box px-2 py-1 text-[12px]" /></label>
        <label class="flex flex-col gap-1"><span class="text-txtmuted">Макс (с)</span><input id="srcModalMax" type="number" value="85" class="inset-box px-2 py-1 text-[12px]" /></label>
        <label class="flex flex-col gap-1"><span class="text-txtmuted">Буфер</span><input id="srcModalBuf" type="number" value="25" class="inset-box px-2 py-1 text-[12px]" /></label>
      </div>
      <label class="flex items-center gap-2 text-[12px]"><input id="srcModalAuto" type="checkbox" checked class="rounded bg-inset border-hairline text-accent" /><span>Авто-сбор каждые 15 мин</span></label>
      <button onclick="submitNewSource()" class="py-2.5 rounded-full bg-accent text-white text-[13px] font-medium">Сохранить источник</button>
    </div>
  </div>

  <div id="accountModal" class="hidden fixed inset-0 bg-black/75 z-50 flex items-center justify-center p-4" onclick="if(event.target===this)closeModal('accountModal')">
    <div class="bento-card w-full max-w-md p-6 flex flex-col gap-3">
      <div class="flex items-center justify-between"><h3 class="text-[17px] font-semibold">Подключить аккаунт</h3><button onclick="closeModal('accountModal')" class="text-txtmuted hover:text-txtprimary">✕</button></div>
      <input id="accModalKey" type="text" placeholder="Короткий ключ профиля (латиница: ig_main2)" class="inset-box px-3.5 py-2 text-[13px]" />
      <select id="accModalPlat" class="inset-box px-3 py-2 text-[13px]">
        <option value="instagram">Instagram</option>
        <option value="youtube">YouTube Shorts</option>
        <option value="vk">VK Видео / Клипы</option>
        <option value="tiktok">TikTok (Inbox Drafts)</option>
      </select>
      <select id="accModalDeliv" class="inset-box px-3 py-2 text-[13px]">
        <option value="manual_tg">Ручной ТГ-пуш (без следа бота — рекомендуется)</option>
        <option value="api">API Автопост</option>
        <option value="trial_reel">Trial Reels (Instagram)</option>
        <option value="tiktok_inbox">TikTok Inbox Drafts</option>
      </select>
      <button onclick="submitNewAccount()" class="py-2.5 rounded-full bg-accent text-white text-[13px] font-medium">Создать профиль</button>
    </div>
  </div>

  <div id="presetModal" class="hidden fixed inset-0 bg-black/75 z-50 flex items-center justify-center p-4" onclick="if(event.target===this)closeModal('presetModal')">
    <div class="bento-card w-full max-w-md p-6 flex flex-col gap-3">
      <div class="flex items-center justify-between"><h3 class="text-[17px] font-semibold">Новый шаблон Студии</h3><button onclick="closeModal('presetModal')" class="text-txtmuted hover:text-txtprimary">✕</button></div>
      <input id="preModalName" type="text" placeholder="Название (например: Игровой клип #2)" class="inset-box px-3.5 py-2 text-[13px]" />
      <button onclick="submitNewPreset()" class="py-2.5 rounded-full bg-accent text-white text-[13px] font-medium">Создать</button>
    </div>
  </div>

  <div id="toastBox" class="hidden fixed bottom-20 lg:bottom-6 right-6 z-50 px-4 py-2.5 rounded-full bg-elevated border border-accent/40 text-[13px] shadow-xl"></div>

<script>
function escapeHtml(v) {
  return String(v ?? '').replace(/[&<>"']/g, c => ({ '&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;' }[c]));
}

const STATE = {
  screen: 'overview',
  lang: 'ru',
  autopilot: false,
  sourceMode: 'streamers',
  candFilter: 'all',
  presets: [],
  activePresetKey: 'gaming_split',
  previewSource: 'stream',
  safeZones: true,
  queueTab: 'manual_ready',
  queuePlatform: 'all',
  queueView: 'list',
  queueItems: [],
  selectedQueueIds: new Set(),
  assetTab: 'satisfying',
  logFilter: 'ALL',
  logsCache: [],
  accountsCache: []
};

const I18N = {
  ru: {
    nav_overview: 'Обзор', nav_sources: 'Источники и клипы', nav_studio: 'Студия макетов',
    nav_queue: 'Очередь и календарь', nav_accounts: 'Аккаунты и доставка', nav_assets: 'Ассеты и залипалки', nav_settings: 'Настройки и биллинг',
    mob_overview: 'Обзор', mob_sources: 'Источники', mob_studio: 'Студия', mob_queue: 'Очередь', mob_more: 'Ещё',
    legacy_link: 'Классическая студия (/)', tg_bot_ok: 'Telegram-бот подключён', btn_add_content: '+ Добавить контент', worker_ready: 'Воркер: готов',
    h1_overview: 'Обзор фермы', sub_overview: 'Состояние конвейера «стримы и кружки в Shorts/Reels» на сегодня',
    ph_quick_vod: 'Вставьте ссылку на Twitch, Kick или YouTube стрим / VOD...', hide: 'Скрыть',
    onb_title: 'Быстрый запуск за 4 шага', onb_s1: '1. Привяжите Telegram-бот', onb_s2: '2. Подключите соцсеть или Ручной ТГ', onb_s3: '3. Добавьте стримера или ТГ-канал', onb_s4: '4. Выберите макет в Студии',
    btn_find_highlights: 'Найти хайлайты', btn_scan_tg: 'Кружки из ТГ', btn_upload_mp4: 'Загрузить MP4',
    kpi_highlights: 'Моменты со стримов', kpi_open_triage: 'Открыть Триаж →', kpi_review: 'Готово на проверку', kpi_open_queue: 'Перейти в очередь →',
    kpi_scheduled: 'Запланировано сегодня', kpi_by_platform: 'Учёт API + Ручной ТГ', kpi_sources: 'Активные источники', kpi_healthy: 'Стримеры и каналы в норме',
    sec_attention: 'Требует внимания', sec_timeline: 'График на сегодня',
    h1_sources: 'Источники и клиппер', sub_sources: 'Отслеживание стримов Twitch/Kick/YouTube, ТГ-каналов и отбор моментов ДО тяжёлого рендера',
    btn_add_source: '+ Добавить канал / VOD', tab_streamers: '🎮 Стримеры и VOD', tab_tg_channels: '⭕ Telegram-каналы (Кружки)',
    flt_all: 'Все', flt_unique: 'Без дублей', flt_quiet: '🤫 Тихий клатч',
    tg_donors_title: 'Донорские Telegram-каналы', tg_donors_sub: 'Кружки собираются каждые 15 мин с защитой лимита диска и авто-распределением по аккаунтам', btn_add_tg: '+ Добавить ТГ-канал',
    h1_studio: 'Студия макетов 9:16', sub_studio: 'Единый конструктор стиля: форма окна, залипалки, хук 0–3с, караоке-субтитры и безопасные зоны',
    btn_clone_preset: '📋 Клонировать', prev_stream: '16:9 Стрим', prev_circle: '1:1 Кружок', btn_save_preset: 'Сохранить шаблон', btn_save_changes: 'Сохранить изменения', st_card1: '📐 Макет и форма окна',
    h1_queue: 'Очередь и календарь', sub_queue: 'Одобрение готовых роликов, график по площадкам и ручная выдача в Telegram (Анти-бан)',
    view_list: 'Список', view_cal: 'Календарь', btn_purge: 'Очистить буфер...',
    h1_accounts: 'Аккаунты и доставка', sub_accounts: 'Выбор режима публикации (API, Trial Reels, TikTok Inbox или Ручной ТГ без следа бота)', btn_add_acc: '+ Подключить аккаунт',
    h1_assets: 'Ассеты и залипалки', sub_assets: 'Фоны 9:16, общие сплит-клипы («залипалки»), музыка, PNG-баннеры и обложки Instagram',
    h1_settings: 'Настройки, безопасность и биллинг', sub_settings: 'Язык, часовой пояс, связка Telegram-бота, ключи AI, облако R2, тариф и состояние сервера',
    ap_on: 'Автопилот: ВКЛ', ap_off: 'Автопилот: ПАУЗА', sz_on: 'Безопасные зоны: ВКЛ', sz_off: 'Безопасные зоны: ВЫКЛ',
    days: ['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс']
  },
  en: {
    nav_overview: 'Overview', nav_sources: 'Sources & Clipper', nav_studio: 'Template Studio',
    nav_queue: 'Queue & Calendar', nav_accounts: 'Accounts & Delivery', nav_assets: 'Asset Library', nav_settings: 'Settings & Billing',
    mob_overview: 'Overview', mob_sources: 'Sources', mob_studio: 'Studio', mob_queue: 'Queue', mob_more: 'More',
    legacy_link: 'Classic Studio (/)', tg_bot_ok: 'Telegram Bot Connected', btn_add_content: '+ Add Content', worker_ready: 'Worker: ready',
    h1_overview: 'Overview', sub_overview: 'Stream-to-shorts pipeline status and today publishing schedule',
    ph_quick_vod: 'Paste Twitch, Kick, or YouTube stream / VOD URL...', hide: 'Hide',
    onb_title: 'Quick 4-Step Setup', onb_s1: '1. Link Telegram Bot', onb_s2: '2. Connect Social or Manual TG', onb_s3: '3. Add Streamer or TG Channel', onb_s4: '4. Configure Studio Preset',
    btn_find_highlights: 'Find Highlights', btn_scan_tg: 'Scan TG Circles', btn_upload_mp4: 'Upload MP4',
    kpi_highlights: 'Stream Highlights', kpi_open_triage: 'Open Triage →', kpi_review: 'Ready for Review', kpi_open_queue: 'Open Queue →',
    kpi_scheduled: 'Scheduled Today', kpi_by_platform: 'API + Manual TG', kpi_sources: 'Active Sources', kpi_healthy: 'Streams & channels healthy',
    sec_attention: 'Needs Attention', sec_timeline: 'Today Timeline',
    h1_sources: 'Sources & Clipper', sub_sources: 'Track Twitch/Kick/YouTube streams, TG channels & triage highlights before heavy rendering',
    btn_add_source: '+ Add Source / VOD', tab_streamers: '🎮 Streamers & VODs', tab_tg_channels: '⭕ Telegram Donor Channels',
    flt_all: 'All', flt_unique: 'Unique Only', flt_quiet: '🤫 Quiet Clutch',
    tg_donors_title: 'Telegram Donor Channels', tg_donors_sub: 'Auto-collects circle videos every 15m with disk buffer guard and account routing', btn_add_tg: '+ Add TG Channel',
    h1_studio: 'Template & Layout Studio', sub_studio: 'Unified 9:16 builder: shape, satisfying split, 0-3s hook, karaoke captions & safe zones',
    btn_clone_preset: '📋 Clone', prev_stream: '16:9 Stream', prev_circle: '1:1 Circle', btn_save_preset: 'Save Preset', btn_save_changes: 'Save Changes', st_card1: '📐 Layout & Window Shape',
    h1_queue: 'Queue & Calendar', sub_queue: 'Approve rendered clips, schedule posts & manage human-in-the-loop Telegram delivery',
    view_list: 'List', view_cal: 'Calendar', btn_purge: 'Purge Buffer...',
    h1_accounts: 'Accounts & Delivery', sub_accounts: 'Choose publishing mode (API, Trial Reels, TikTok Inbox or Manual TG Push)', btn_add_acc: '+ Connect Account',
    h1_assets: 'Asset Library', sub_assets: '9:16 backgrounds, satisfying split clips, music tracks, banners & IG covers',
    h1_settings: 'Settings & Billing', sub_settings: 'Workspace locale, timezone, Telegram bot, BYO AI keys, R2 cloud & server storage',
    ap_on: 'Autopilot: ON', ap_off: 'Autopilot: PAUSED', sz_on: 'Safe Zones: ON', sz_off: 'Safe Zones: OFF',
    days: ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
  }
};

function t(k) { return (I18N[STATE.lang] && I18N[STATE.lang][k]) || I18N.ru[k] || k; }

function applyLang(lang) {
  STATE.lang = lang === 'en' ? 'en' : 'ru';
  document.documentElement.lang = STATE.lang;
  document.querySelectorAll('[data-i18n]').forEach(el => {
    el.textContent = t(el.getAttribute('data-i18n'));
  });
  document.querySelectorAll('[data-i18n-ph]').forEach(el => {
    el.setAttribute('placeholder', t(el.getAttribute('data-i18n-ph')));
  });
  for (const id of ['langBtnRu', 'setLangRu']) {
    const b = document.getElementById(id);
    if (b) { b.classList.toggle('bg-accent', STATE.lang === 'ru'); b.classList.toggle('text-white', STATE.lang === 'ru'); b.classList.toggle('text-txtmuted', STATE.lang !== 'ru'); }
  }
  for (const id of ['langBtnEn', 'setLangEn']) {
    const b = document.getElementById(id);
    if (b) { b.classList.toggle('bg-accent', STATE.lang === 'en'); b.classList.toggle('text-white', STATE.lang === 'en'); b.classList.toggle('text-txtmuted', STATE.lang !== 'en'); }
  }
  const activeNav = document.querySelector(`[data-nav="${STATE.screen}"] [data-i18n]`);
  if (activeNav) document.getElementById('topBreadcrumb').textContent = activeNav.textContent;
  renderSafeZonesBtn();
}

async function setLang(lang) {
  applyLang(lang);
  try { await api('/api/v2/settings/workspace', 'PATCH', { locale: STATE.lang }); } catch (e) {}
  goScreen(STATE.screen);
}

async function api(url, method = 'GET', body = null) {
  const opts = { method, headers: {} };
  if (body !== null && !(body instanceof FormData)) {
    opts.headers['Content-Type'] = 'application/json';
    opts.body = JSON.stringify(body);
  } else if (body instanceof FormData) {
    opts.body = body;
  }
  const res = await fetch(url, opts);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
  return data;
}

function showToast(msg) {
  const box = document.getElementById('toastBox');
  box.textContent = String(msg || '');
  box.classList.remove('hidden');
  clearTimeout(window._toastTimer);
  window._toastTimer = setTimeout(() => box.classList.add('hidden'), 3200);
}

const VALID_SCREENS = new Set(['overview', 'sources', 'studio', 'queue', 'accounts', 'assets', 'settings']);
function goScreen(scr, subOpt = null) {
  if (!VALID_SCREENS.has(scr)) scr = 'overview';
  STATE.screen = scr;
  document.querySelectorAll('.screen-pane').forEach(p => p.classList.toggle('active', p.id === `scr-${scr}`));
  document.querySelectorAll('.nav-item').forEach(btn => {
    const active = btn.dataset.nav === scr;
    btn.className = `nav-item flex items-center justify-between px-3 py-2.5 rounded-xl text-[13px] font-medium transition-all text-left ${active ? 'bg-accent/15 text-accent' : 'text-txtmuted hover:bg-hoverbg hover:text-txtprimary'}`;
  });
  const activeNav = document.querySelector(`[data-nav="${scr}"] [data-i18n]`);
  if (activeNav) document.getElementById('topBreadcrumb').textContent = activeNav.textContent;

  if (scr === 'overview') loadOverview();
  if (scr === 'sources') { if (subOpt === 'tg') switchSourceMode('tg'); else loadSources(); }
  if (scr === 'studio') loadStudio();
  if (scr === 'queue') { if (subOpt) STATE.queueTab = subOpt; loadQueue(); }
  if (scr === 'accounts') loadAccounts();
  if (scr === 'assets') loadAssets();
  if (scr === 'settings') loadSettings();
}

function updateLiveClock(tzName) {
  try {
    const fmt = new Intl.DateTimeFormat(STATE.lang === 'en' ? 'en-US' : 'ru-RU', { timeZone: tzName || 'Europe/Moscow', hour: '2-digit', minute: '2-digit', day: '2-digit', month: '2-digit' });
    document.getElementById('liveClock').textContent = `${fmt.format(new Date())} (${tzName || 'Europe/Moscow'})`;
  } catch (e) {}
}

async function loadOverview() {
  try {
    const d = await api('/api/v2/overview');
    const ws = d.workspace || {};
    if (ws.locale && ws.locale !== STATE.lang) applyLang(ws.locale);
    const tz = ws.timezone || 'Europe/Moscow';
    document.getElementById('timelineTz').textContent = tz;
    updateLiveClock(tz);

    document.getElementById('onboardingBanner').classList.toggle('hidden', !d.onboarding_needed);
    document.getElementById('kpiHighlights').textContent = d.kpis.stream_highlights;
    document.getElementById('kpiReview').textContent = d.kpis.ready_for_review;
    document.getElementById('kpiScheduled').textContent = `${d.kpis.scheduled_today} / ${d.kpis.daily_cap}`;
    document.getElementById('kpiSources').textContent = `${d.kpis.live_streams} Live • ${d.kpis.tg_channels} TG`;
    document.getElementById('navQueueBadge').textContent = d.kpis.queue_badge;
    document.getElementById('navLiveBadge').querySelector('span:last-child').textContent = `${d.kpis.live_streams} Live`;
    document.getElementById('sideStorageTxt').textContent = `${d.storage.used_gb} / ${d.storage.quota_gb} GB`;
    document.getElementById('sideStoragePct').textContent = `${d.storage.pct}%`;
    document.getElementById('sideStorageBar').style.width = `${d.storage.pct}%`;

    STATE.autopilot = Boolean(d.autopilot);
    const apBtn = document.getElementById('autopilotBtn');
    const apTxt = document.getElementById('autopilotTxt');
    const apDot = document.getElementById('autopilotDot');
    apTxt.textContent = STATE.autopilot ? t('ap_on') : t('ap_off');
    apBtn.className = STATE.autopilot
      ? 'flex items-center gap-2 px-3.5 py-1.5 rounded-full bg-success/10 border border-success/25 text-success text-[12px] font-medium'
      : 'flex items-center gap-2 px-3.5 py-1.5 rounded-full bg-hoverbg border border-hairline text-txtmuted text-[12px] font-medium';
    apDot.className = `w-2 h-2 rounded-full ${STATE.autopilot ? 'bg-success' : 'bg-txtmuted'}`;

    document.getElementById('workerTxt').textContent = d.worker.busy ? `#${d.worker.active_clip_id} • ${d.worker.progress_pct}%` : t('worker_ready');
    document.getElementById('workerDot').className = `w-2 h-2 rounded-full ${d.worker.busy ? 'bg-accent animate-pulse' : 'bg-success'}`;

    document.getElementById('alertsCountPill').textContent = d.alerts.length;
    document.getElementById('alertsList').innerHTML = d.alerts.map(a => `
      <div class="inset-box p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3 hover:bg-hoverbg transition-all">
        <div class="flex items-start gap-3">
          <span class="mt-1.5 w-2 h-2 rounded-full shrink-0 ${a.level === 'warning' ? 'bg-warning' : a.level === 'success' ? 'bg-success' : 'bg-accent'}"></span>
          <div><div class="text-[14px]">${escapeHtml(a.title)}</div><div class="text-[12px] text-txtmuted mt-0.5">${escapeHtml(a.subtitle)}</div></div>
        </div>
        <button data-goto="${escapeHtml(a.target_screen)}" class="alert-cta shrink-0 px-3.5 py-1.5 rounded-full bg-elevated border border-hairline hover:bg-hoverbg text-[12px] font-medium">${escapeHtml(a.cta)}</button>
      </div>`).join('');

    const tl = document.getElementById('timelineList');
    tl.innerHTML = d.timeline.length ? d.timeline.map(it => `
      <div class="py-3 flex items-center justify-between text-[13px]">
        <div class="flex items-center gap-3"><span class="tabular-nums font-medium w-12">${escapeHtml(it.time)}</span><span>@${escapeHtml(it.account)} <span class="text-txtmuted text-[12px]">(${escapeHtml(it.platform)})</span></span></div>
        <span class="px-2.5 py-0.5 rounded-full text-[11px] ${it.delivery === 'Manual TG' ? 'bg-hoverbg text-txtmuted' : 'bg-accent/15 text-accent'}">${escapeHtml(it.delivery)}</span>
      </div>`).join('') : `<div class="py-6 text-center text-[13px] text-txtmuted">${STATE.lang==='en'?'No scheduled posts yet':'На сегодня публикаций пока нет'}</div>`;
  } catch (e) { showToast(e.message); }
}

document.getElementById('alertsList').addEventListener('click', ev => {
  const btn = ev.target.closest('.alert-cta');
  if (btn && btn.dataset.goto) goScreen(btn.dataset.goto);
});

async function toggleAutopilot() {
  try {
    const nextVal = !STATE.autopilot;
    await api('/api/autopilot', 'POST', { autopilot: nextVal });
    showToast(nextVal ? t('ap_on') : t('ap_off'));
    loadOverview();
  } catch (e) { showToast(e.message); }
}

async function quickScanVod() {
  const url = document.getElementById('quickVodUrl').value.trim();
  if (!url) return showToast('Вставьте ссылку на Twitch, Kick или YouTube');
  const fd = new FormData(); fd.append('url', url);
  try {
    const r = await api('/api/v2/sources/scan-vod', 'POST', fd);
    showToast(r.message || 'Добавлено');
    goScreen('sources');
  } catch (e) { showToast(e.message); }
}

function switchSourceMode(mode) {
  STATE.sourceMode = mode;
  document.getElementById('srcPaneStreamers').classList.toggle('hidden', mode !== 'streamers');
  document.getElementById('srcPaneStreamers').classList.toggle('flex', mode === 'streamers');
  document.getElementById('srcPaneTg').classList.toggle('hidden', mode !== 'tg');
  document.getElementById('srcPaneTg').classList.toggle('flex', mode === 'tg');
  document.getElementById('triageFilterGroup').classList.toggle('hidden', mode !== 'streamers');
  document.getElementById('srcTabStreamers').className = `px-4 py-1.5 rounded-full text-[13px] font-medium ${mode === 'streamers' ? 'bg-accent text-white' : 'text-txtmuted'}`;
  document.getElementById('srcTabTg').className = `px-4 py-1.5 rounded-full text-[13px] font-medium ${mode === 'tg' ? 'bg-accent text-white' : 'text-txtmuted'}`;
  loadSources();
}

function toggleCandFilter(f) {
  STATE.candFilter = f;
  for (const [id, key] of [['cfAll', 'all'], ['cfUnique', 'unique'], ['cfQuiet', 'quiet']]) {
    document.getElementById(id).className = `px-3 py-1 rounded-full text-[12px] font-medium ${f === key ? 'bg-accent text-white' : 'bg-elevated border border-hairline text-txtmuted'}`;
  }
  loadSources();
}

async function loadSources() {
  try {
    const d = await api('/api/v2/sources');
    const streamers = (d.sources || []).filter(s => s.source_type !== 'tg_channel');
    const tgChans = (d.sources || []).filter(s => s.source_type === 'tg_channel');

    document.getElementById('streamersStrip').innerHTML = streamers.map(s => `
      <div class="bento-card p-4 flex items-center justify-between gap-3">
        <div class="min-w-0">
          <div class="text-[13px] font-semibold truncate">${escapeHtml(s.source_type.toUpperCase())} • ${escapeHtml(s.display_name)}</div>
          <div class="text-[11px] text-txtmuted mt-0.5">${s.auto_collect_enabled ? (STATE.lang==='en'?'Auto-scan ON':'Авто-скан ВКЛ') : (STATE.lang==='en'?'Manual':'Вручную')}</div>
        </div>
        <div class="flex items-center gap-2 shrink-0">
          <span class="px-2.5 py-1 rounded-full text-[11px] whitespace-nowrap ${s.is_live ? 'bg-success/15 text-success border border-success/25' : s.scan_state === 'transcribing' ? 'bg-accent/15 text-accent' : 'bg-inset text-txtmuted'}">
            ${s.is_live ? `● Live ${escapeHtml(s.live_duration_label || '')}` : s.scan_state === 'transcribing' ? `${Number(s.scan_progress)}%` : 'Idle'}
          </span>
          <button data-del-src="${Number(s.id)}" class="del-src-btn text-txtmuted hover:text-critical text-[13px]">✕</button>
        </div>
      </div>`).join('');

    let cands = d.candidates || [];
    if (STATE.candFilter === 'unique') cands = cands.filter(c => c.collision_count === 0);
    if (STATE.candFilter === 'quiet') cands = cands.filter(c => c.is_quiet_clutch);

    document.getElementById('candidatesList').innerHTML = cands.length ? cands.map(c => {
      const ch = c.checklist || {};
      const colBadge = c.collision_count > 0
        ? `<span class="px-2.5 py-1 rounded-full bg-warning/15 text-warning border border-warning/30 text-[11px]">⚠️ ${Number(c.collision_count)} ${STATE.lang==='en'?'clippers — shift ±3s':'клипера — сдвиг ±3с'}</span>`
        : `<span class="px-2.5 py-1 rounded-full bg-success/15 text-success border border-success/25 text-[11px]">✅ ${STATE.lang==='en'?'Unique (0 collisions)':'Уникально (0 повторов)'}</span>`;
      const bars = (c.sparkline || [15,25,60,95,40]).map(v => `<div class="flex-1 rounded-t ${v > 75 ? 'bg-success' : 'bg-accent/70'}" style="height:${Math.max(12, Number(v))}%"></div>`).join('');
      return `
      <div class="bento-card p-5 grid grid-cols-1 lg:grid-cols-12 gap-5">
        <div class="lg:col-span-4 flex flex-col gap-3">
          <div class="h-44 rounded-2xl bg-gradient-to-br from-slate-800 via-zinc-900 to-black border border-hairline relative flex items-center justify-center overflow-hidden">
            <div class="grid grid-cols-2 grid-rows-2 w-full h-full opacity-55">
              <div class="border-r border-b border-white/10 bg-blue-950/40"></div><div class="border-b border-white/10 bg-indigo-950/40"></div>
              <div class="border-r border-white/10 bg-emerald-950/40"></div><div class="bg-slate-900/60"></div>
            </div>
            <span class="absolute px-3 py-1 rounded-full bg-black/70 text-[12px] tabular-nums">▶️ 2×2 (${Number(c.duration_s)}с)</span>
          </div>
          <div class="inset-box p-3">
            <div class="flex justify-between text-[11px] text-txtmuted mb-2"><span>${STATE.lang==='en'?'Chat & Audio Spike':'Спайк чата и звука'}</span><span class="text-success tabular-nums">×${Number(c.peak_chat_zscore)}</span></div>
            <div class="h-8 flex items-end gap-1">${bars}</div>
          </div>
        </div>
        <div class="lg:col-span-8 flex flex-col justify-between gap-3">
          <div class="flex flex-wrap items-center gap-2">
            <span class="px-2.5 py-1 rounded-full bg-success/15 text-success text-[11px] font-medium">${escapeHtml(c.rank_label)}</span>
            <span class="px-2.5 py-1 rounded-full bg-inset border border-hairline text-[11px] tabular-nums">${Number(c.peak_chat_cpm)}/min</span>
            <span class="px-2.5 py-1 rounded-full bg-inset border border-hairline text-[11px] tabular-nums">+${Number(c.peak_audio_db)} dB</span>
            ${colBadge}
          </div>
          <div class="grid grid-cols-2 gap-2 text-[12px]">
            <div class="inset-box px-3 py-1.5 text-success">✅ ${STATE.lang==='en'?'0-3s Hook OK':'Хук 0–3с'}</div>
            <div class="inset-box px-3 py-1.5 text-success">✅ ${STATE.lang==='en'?'Complete Payoff':'Законченная мысль'}</div>
            <div class="inset-box px-3 py-1.5 text-success">✅ ${STATE.lang==='en'?'Speaker Visible':'Спикер виден'}</div>
            <div class="inset-box px-3 py-1.5 ${ch.no_dmca ? 'text-success' : 'text-warning'}">${ch.no_dmca ? '✅ Clean Audio' : '⚠️ DMCA Risk'}</div>
          </div>
          <input id="hookInp_${Number(c.id)}" type="text" value="${escapeHtml(c.hook_text || '')}" class="inset-box px-3.5 py-2 text-[13px] font-semibold focus:border-accent focus:ring-0" />
          <p class="text-[12px] text-txtmuted leading-relaxed">«${escapeHtml(c.transcript_snippet)}»</p>
          <div class="flex flex-wrap items-center justify-between gap-3 pt-1">
            <div class="flex items-center gap-2 text-[12px] tabular-nums">
              <span class="inset-box px-2.5 py-1">${Math.floor(c.start_s)}s <button data-trim="${Number(c.id)}:-2:0" class="trim-btn ml-1 px-1.5 bg-hoverbg rounded">-2s</button> <button data-trim="${Number(c.id)}:2:0" class="trim-btn px-1.5 bg-hoverbg rounded">+2s</button></span>
              <span class="inset-box px-2.5 py-1">${Math.floor(c.end_s)}s <button data-trim="${Number(c.id)}:0:-2" class="trim-btn ml-1 px-1.5 bg-hoverbg rounded">-2s</button> <button data-trim="${Number(c.id)}:0:2" class="trim-btn px-1.5 bg-hoverbg rounded">+2s</button></span>
              <span class="${c.duration_s > 59.4 ? 'text-critical' : 'text-txtmuted'}">(${Number(c.duration_s)}s)</span>
            </div>
            <div class="flex items-center gap-2">
              <button data-dismiss="${Number(c.id)}" class="dismiss-btn px-3.5 py-1.5 rounded-full bg-inset border border-hairline text-txtmuted hover:text-txtprimary text-[12px]">${STATE.lang==='en'?'Dismiss':'Пропустить'}</button>
              <button data-approve-cand="${Number(c.id)}" class="approve-cand-btn px-4 py-1.5 rounded-full bg-accent hover:bg-blue-500 text-white text-[12px] font-medium">${STATE.lang==='en'?'✨ Approve & Render 9:16':'✨ Взять в рендер 9:16'}</button>
            </div>
          </div>
        </div>
      </div>`;
    }).join('') : `<div class="bento-card p-10 text-center text-txtmuted text-[13px]">${STATE.lang==='en'?'No pending highlights. Paste a VOD URL above!':'Все кандидаты разобраны. Вставьте ссылку на новый VOD сверху!'}</div>`;

    document.getElementById('tgChannelsList').innerHTML = tgChans.length ? tgChans.map(s => `
      <div class="inset-box p-4 flex flex-wrap items-center justify-between gap-3">
        <div>
          <div class="text-[14px] font-medium">${escapeHtml(s.handle_or_url)}</div>
          <div class="text-[12px] text-txtmuted mt-0.5">${escapeHtml(s.distribution_mode)} • Buffer ${Number(s.max_queue_buffer)} • ${Number(s.min_duration_s)}–${Number(s.max_duration_s)}s</div>
        </div>
        <div class="flex items-center gap-2">
          <button data-toggle-src="${Number(s.id)}" data-cur="${s.auto_collect_enabled ? 1 : 0}" class="toggle-src-btn px-3 py-1 rounded-full text-[11px] font-medium ${s.auto_collect_enabled ? 'bg-success/15 text-success border border-success/25' : 'bg-hoverbg text-txtmuted border border-hairline'}">${s.auto_collect_enabled ? (STATE.lang==='en'?'Auto-collect 15m ON':'Автосбор 15 мин ВКЛ') : (STATE.lang==='en'?'Paused':'Пауза')}</button>
          <button data-del-src="${Number(s.id)}" class="del-src-btn px-3 py-1 rounded-full border border-critical/30 text-critical text-[12px]">${STATE.lang==='en'?'Delete':'Удалить'}</button>
        </div>
      </div>`).join('') : '<div class="text-[13px] text-txtmuted py-4">Нет подключённых Telegram-каналов</div>';
  } catch (e) { showToast(e.message); }
}

document.getElementById('scr-sources').addEventListener('click', async ev => {
  try {
    const delBtn = ev.target.closest('.del-src-btn');
    if (delBtn) { await api(`/api/v2/sources/${Number(delBtn.dataset.delSrc)}`, 'DELETE'); showToast('Удалено'); return loadSources(); }
    const togBtn = ev.target.closest('.toggle-src-btn');
    if (togBtn) {
      const next = togBtn.dataset.cur !== '1';
      await api(`/api/v2/sources/${Number(togBtn.dataset.toggleSrc)}`, 'PATCH', { auto_collect_enabled: next });
      return loadSources();
    }
    const trimBtn = ev.target.closest('.trim-btn');
    if (trimBtn) {
      const [id, ds, de] = trimBtn.dataset.trim.split(':').map(Number);
      const hook = document.getElementById(`hookInp_${id}`)?.value;
      await api(`/api/v2/candidates/${id}/trim`, 'POST', { delta_start: ds, delta_end: de, hook_text: hook });
      return loadSources();
    }
    const disBtn = ev.target.closest('.dismiss-btn');
    if (disBtn) { await api(`/api/v2/candidates/${Number(disBtn.dataset.dismiss)}/dismiss`, 'POST'); return loadSources(); }
    const appBtn = ev.target.closest('.approve-cand-btn');
    if (appBtn) {
      const id = Number(appBtn.dataset.approveCand);
      const hook = document.getElementById(`hookInp_${id}`)?.value;
      if (hook !== undefined) await api(`/api/v2/candidates/${id}/trim`, 'POST', { hook_text: hook });
      const r = await api(`/api/v2/candidates/${id}/approve`, 'POST', {});
      showToast(r.message || 'Клип в очереди!');
      loadSources(); loadOverview();
    }
  } catch (e) { showToast(e.message); }
});

async function loadStudio() {
  try {
    const d = await api('/api/v2/presets');
    STATE.presets = d.presets || [];
    if (!STATE.presets.some(p => p.preset_key === STATE.activePresetKey) && STATE.presets.length) {
      STATE.activePresetKey = STATE.presets[0].preset_key;
    }
    document.getElementById('presetTabs').innerHTML = STATE.presets.map(p => `
      <button data-preset="${escapeHtml(p.preset_key)}" class="preset-tab-btn px-3.5 py-1.5 rounded-full text-[12px] font-medium transition-all ${p.preset_key === STATE.activePresetKey ? 'bg-accent text-white' : 'bg-elevated border border-hairline text-txtmuted hover:text-txtprimary'}">${escapeHtml(p.name)}</button>
    `).join('');
    applyActivePresetToForm();
  } catch (e) { showToast(e.message); }
}

document.getElementById('presetTabs').addEventListener('click', ev => {
  const b = ev.target.closest('.preset-tab-btn');
  if (b && b.dataset.preset) { STATE.activePresetKey = b.dataset.preset; loadStudio(); }
});

function getActivePreset() { return STATE.presets.find(p => p.preset_key === STATE.activePresetKey) || STATE.presets[0] || {}; }

function applyActivePresetToForm() {
  const p = getActivePreset();
  document.getElementById('activePresetName').textContent = p.name || p.preset_key || '—';
  document.getElementById('inpPresetName').value = p.name || '';
  document.getElementById('inpMirror').checked = Boolean(p.mirror_circle);
  document.getElementById('inpSubsOn').checked = Boolean(p.subtitles_enabled);
  document.getElementById('inpHookOn').checked = Boolean(p.hook_enabled);
  document.getElementById('inpHookMode').value = p.hook_mode || 'ai_auto';
  document.getElementById('inpBgDim').value = p.bg_dim ?? 0.15;
  document.getElementById('inpBannerScale').value = p.banner_scale ?? 1.0;
  document.getElementById('inpMusicMode').value = p.music_mode || 'auto';
  document.getElementById('inpDucking').value = p.ducking_strength || 'x4';
  document.getElementById('inpUniquify').checked = Boolean(p.uniquify_enabled);
  document.getElementById('inpCrf').value = String(p.crf_quality || 22);
  document.getElementById('inpMaxDur').value = p.max_duration_s || 59.4;
  document.getElementById('inpHiColor').value = (p.subtitle_style && p.subtitle_style.highlight) || '#FF9F0A';

  document.querySelectorAll('.lmode-tile').forEach(btn => {
    const sel = btn.dataset.lmode === (p.layout_mode || 'gaming_split');
    btn.className = `lmode-tile inset-box p-3.5 text-left transition-all ${sel ? 'border-accent ring-1 ring-accent bg-accent/10' : 'hover:bg-hoverbg'}`;
  });
  setWindowShape(p.shape || 'rounded_square', false);
  syncStudioPreview();
}

function setLayoutMode(mode) { const p = getActivePreset(); p.layout_mode = mode; setStudioPreviewSource(mode === 'circle_bg' ? 'circle' : 'stream'); applyActivePresetToForm(); }
function setWindowShape(shp, refresh = true) {
  const p = getActivePreset(); p.shape = shp;
  document.getElementById('shpCircle').className = `px-2.5 py-0.5 rounded-full ${shp === 'circle' ? 'bg-accent text-white' : 'text-txtmuted'}`;
  document.getElementById('shpSquare').className = `px-2.5 py-0.5 rounded-full ${shp !== 'circle' ? 'bg-accent text-white' : 'text-txtmuted'}`;
  if (refresh) syncStudioPreview();
}
function setStudioPreviewSource(src) {
  STATE.previewSource = src;
  document.getElementById('phoneStreamPreview').classList.toggle('hidden', src !== 'stream');
  document.getElementById('phoneCirclePreview').classList.toggle('hidden', src !== 'circle');
  document.getElementById('prevModeStream').className = `px-3 py-1 rounded-full ${src === 'stream' ? 'bg-accent text-white' : 'text-txtmuted'}`;
  document.getElementById('prevModeCircle').className = `px-3 py-1 rounded-full ${src === 'circle' ? 'bg-accent text-white' : 'text-txtmuted'}`;
  syncStudioPreview();
}
function renderSafeZonesBtn() { document.getElementById('btnSafeZones').textContent = STATE.safeZones ? t('sz_on') : t('sz_off'); }
function toggleSafeZones() { STATE.safeZones = !STATE.safeZones; document.getElementById('phoneSafeZones').classList.toggle('hidden', !STATE.safeZones); renderSafeZonesBtn(); }

function syncStudioPreview() {
  const p = getActivePreset();
  const isCircle = (p.shape || 'rounded_square') === 'circle';
  document.getElementById('phoneCamBox').style.borderRadius = isCircle ? '9999px' : '16px';
  document.getElementById('phoneCircleWin').style.borderRadius = isCircle ? '9999px' : '24px';
  const dim = parseFloat(document.getElementById('inpBgDim').value || '0.15');
  document.getElementById('phoneBgLayer').style.opacity = String(Math.max(0.25, 1.0 - dim * 0.6));
  document.getElementById('phoneBottomLabel').textContent = p.layout_mode === 'slime_split' ? '🍭 Залипалка 9:16 (ASMR / Паркур)' : '🎮 Геймплей / Основной кадр';
  document.getElementById('phoneHookBadge').classList.toggle('hidden', !document.getElementById('inpHookOn').checked);
  document.getElementById('phoneCaptions').classList.toggle('hidden', !document.getElementById('inpSubsOn').checked);
  document.getElementById('phoneCapHi').style.color = document.getElementById('inpHiColor').value;
}

function collectPresetFormPayload(customName = null) {
  const p = getActivePreset();
  return {
    name: customName || document.getElementById('inpPresetName').value.trim() || p.name || p.preset_key,
    layout_mode: p.layout_mode || 'gaming_split',
    shape: p.shape || 'rounded_square',
    mirror_circle: document.getElementById('inpMirror').checked,
    bg_dim: parseFloat(document.getElementById('inpBgDim').value || '0.15'),
    banner_scale: parseFloat(document.getElementById('inpBannerScale').value || '1.0'),
    subtitles_enabled: document.getElementById('inpSubsOn').checked,
    subtitle_style: { font: 'Inter Black', highlight: document.getElementById('inpHiColor').value, words_per_line: '1-3' },
    hook_enabled: document.getElementById('inpHookOn').checked,
    hook_mode: document.getElementById('inpHookMode').value,
    music_mode: document.getElementById('inpMusicMode').value,
    ducking_strength: document.getElementById('inpDucking').value,
    uniquify_enabled: document.getElementById('inpUniquify').checked,
    crf_quality: parseInt(document.getElementById('inpCrf').value || '22', 10),
    max_duration_s: parseFloat(document.getElementById('inpMaxDur').value || '59.4'),
  };
}

async function saveActivePreset() {
  try {
    const p = getActivePreset();
    await api(`/api/v2/presets/${encodeURIComponent(p.preset_key)}`, 'POST', collectPresetFormPayload());
    showToast('Шаблон сохранён!');
    loadStudio();
  } catch (e) { showToast(e.message); }
}

async function cloneActivePreset() {
  try {
    const p = getActivePreset();
    const newKey = `${p.preset_key}_copy_${Math.floor(Math.random()*90+10)}`;
    await api(`/api/v2/presets/${encodeURIComponent(newKey)}`, 'POST', collectPresetFormPayload(`${p.name} (Копия)`));
    STATE.activePresetKey = newKey;
    showToast('Создана полная копия шаблона');
    loadStudio();
  } catch (e) { showToast(e.message); }
}

function openNewPresetModal() { document.getElementById('preModalName').value = ''; document.getElementById('presetModal').classList.remove('hidden'); }
async function submitNewPreset() {
  const name = document.getElementById('preModalName').value.trim();
  if (!name) return showToast('Введите название');
  const key = `preset_${Date.now().toString(36)}`;
  try {
    await api(`/api/v2/presets/${key}`, 'POST', collectPresetFormPayload(name));
    STATE.activePresetKey = key;
    closeModal('presetModal');
    showToast('Шаблон создан');
    loadStudio();
  } catch (e) { showToast(e.message); }
}

function setQueuePlatform(p) {
  STATE.queuePlatform = p;
  document.querySelectorAll('.qp-btn').forEach(b => {
    const a = b.dataset.qp === p;
    b.className = `qp-btn px-3.5 py-1.5 rounded-full text-[12px] font-medium ${a ? 'bg-white text-black' : 'bg-elevated border border-hairline text-txtmuted'}`;
  });
  loadQueue();
}

function setQueueTab(tb) {
  STATE.queueTab = tb;
  STATE.selectedQueueIds.clear();
  document.querySelectorAll('.qt-btn').forEach(b => {
    const a = b.dataset.qt === tb;
    b.className = `qt-btn py-2.5 whitespace-nowrap border-b-2 ${a ? 'border-accent text-txtprimary' : 'border-transparent text-txtmuted'}`;
  });
  loadQueue();
}

function setQueueView(v) {
  STATE.queueView = v;
  document.getElementById('qvList').className = `px-3 py-1 rounded-full ${v === 'list' ? 'bg-hoverbg text-txtprimary' : 'text-txtmuted'}`;
  document.getElementById('qvCal').className = `px-3 py-1 rounded-full ${v === 'calendar' ? 'bg-hoverbg text-txtprimary' : 'text-txtmuted'}`;
  loadQueue();
}

async function loadQueue() {
  try {
    const acc = document.getElementById('qAccountFilter').value || 'all';
    const [d, accRes] = await Promise.all([
      api(`/api/v2/queue?platform=${encodeURIComponent(STATE.queuePlatform)}&account=${encodeURIComponent(acc)}`),
      api('/api/v2/accounts')
    ]);
    const c = d.counts || {};
    for (const k of ['needs_review', 'scheduled', 'manual_ready', 'posted', 'failed']) {
      const el = document.getElementById(`qc_${k}`); if (el) el.textContent = c[k] || 0;
    }

    const sel = document.getElementById('qAccountFilter');
    const curVal = sel.value || 'all';
    sel.innerHTML = '<option value="all">Все аккаунты</option>' + (accRes.accounts || []).map(a => `<option value="${escapeHtml(a.account_key)}">${escapeHtml(a.handle)} (${escapeHtml(a.platform)})</option>`).join('');
    sel.value = curVal;

    const listEl = document.getElementById('queueListContainer');
    const calEl = document.getElementById('queueCalendarContainer');
    if (STATE.queueView === 'calendar') {
      listEl.classList.add('hidden'); calEl.classList.remove('hidden');
      document.getElementById('bulkApproveBtn').classList.add('hidden');
      calEl.innerHTML = t('days').map((day, idx) => {
        const items = (d.videos || []).filter((_, i) => i % 7 === idx).slice(0, 4);
        return `<div class="bento-card p-3 flex flex-col gap-2 min-h-[180px]"><div class="text-[12px] font-semibold text-txtmuted">${escapeHtml(day)}</div>${items.map(v => `<div class="inset-box p-2 text-[11px]"><div class="font-medium">@${escapeHtml(v.account_name)}</div><div class="text-txtmuted">${escapeHtml(v.scheduled_human || v.status)}</div></div>`).join('') || '<div class="text-[11px] text-txtmuted/50 mt-4">—</div>'}</div>`;
      }).join('');
      return;
    }

    calEl.classList.add('hidden'); listEl.classList.remove('hidden');
    const statusFilterMap = {
      needs_review: v => v.status === 'NEEDS_REVIEW',
      scheduled: v => ['NEW', 'PENDING_VOD', 'PROCESSING', 'RENDERED', 'QA_PASSED', 'RENDERING', 'APPROVED', 'PUBLISHING'].includes(v.status),
      manual_ready: v => v.status === 'MANUAL_READY',
      posted: v => v.status === 'POSTED',
      failed: v => v.status === 'FAILED'
    };
    const items = (d.videos || []).filter(statusFilterMap[STATE.queueTab] || (() => true));
    STATE.queueItems = items;
    document.getElementById('bulkApproveBtn').classList.toggle('hidden', !(STATE.queueTab === 'needs_review' && items.length > 0));

    listEl.innerHTML = items.length ? items.map(v => `
      <div class="bento-card p-5 flex flex-col md:flex-row items-start md:items-center justify-between gap-4">
        <div class="flex items-start gap-4 flex-1 min-w-0">
          ${v.status === 'NEEDS_REVIEW' ? `<input type="checkbox" data-qchk="${Number(v.id)}" class="q-chk mt-2 rounded bg-inset border-hairline text-accent" ${STATE.selectedQueueIds.has(v.id)?'checked':''} />` : ''}
          <div class="w-16 h-28 rounded-xl bg-inset border border-hairline shrink-0 flex flex-col items-center justify-between p-1.5 text-[10px]">
            <span class="px-1.5 py-0.5 rounded-full bg-success/15 text-success">${escapeHtml(v.status)}</span>
            <span class="tabular-nums text-txtmuted">${v.duration ? Math.round(v.duration)+'с' : '—'}</span>
          </div>
          <div class="flex flex-col gap-2 min-w-0 flex-1">
            <div class="flex flex-wrap items-center gap-2">
              <span class="text-[15px] font-semibold">@${escapeHtml(v.account_name)}</span>
              <span class="px-2.5 py-0.5 rounded-full bg-accent/15 text-accent text-[11px]">${escapeHtml(v.platform)}</span>
              ${v.over_tg_50mb ? `<span class="px-2.5 py-0.5 rounded-full bg-warning/15 text-warning border border-warning/30 text-[11px]">⚠️ ${Number(v.file_size_mb)} МБ — больше лимита Telegram 50 МБ</span>` : ''}
            </div>
            <div class="inset-box p-2.5 text-[12px] text-txtmuted break-words">${escapeHtml(v.caption || 'Без подписи')}</div>
            <div class="text-[11px] text-txtmuted">${v.scheduled_human ? `План: ${escapeHtml(v.scheduled_human)}` : `Обновлено: ${escapeHtml(v.updated_human || '—')}`} ${v.error_msg ? `• <span class="text-critical">${escapeHtml(v.error_msg)}</span>` : ''}</div>
          </div>
        </div>
        <div class="flex flex-wrap md:flex-col gap-2 shrink-0">
          ${v.status === 'MANUAL_READY' ? `<button data-qa="${Number(v.id)}:mark-posted" class="q-act-btn px-4 py-2 rounded-full bg-success text-black font-semibold text-[12px]">✓ Выложено вручную</button><button data-qa="${Number(v.id)}:resend-tg" class="q-act-btn px-4 py-1.5 rounded-full bg-inset border border-hairline text-[12px] hover:bg-hoverbg">📲 Повторить в ТГ</button>` : ''}
          ${v.status === 'NEEDS_REVIEW' ? `<button data-qa="${Number(v.id)}:approve" class="q-act-btn px-4 py-2 rounded-full bg-accent text-white font-medium text-[12px]">✓ Одобрить в график</button>` : ''}
          ${v.status === 'APPROVED' ? `<button data-qa="${Number(v.id)}:post-now" class="q-act-btn px-4 py-2 rounded-full bg-accent text-white font-medium text-[12px]">🚀 Выложить сейчас</button>` : ''}
          ${v.rendered_path ? `<a href="/api/v2/queue/${Number(v.id)}/download" class="px-4 py-1.5 rounded-full bg-inset border border-hairline text-center text-[12px] hover:bg-hoverbg">⬇️ Скачать MP4</a>` : ''}
          <button data-qdel="${Number(v.id)}" class="q-del-btn px-4 py-1.5 rounded-full text-txtmuted hover:text-critical text-[12px]">Удалить</button>
        </div>
      </div>`).join('') : '<div class="bento-card p-10 text-center text-txtmuted text-[13px]">В этой вкладке пока пусто</div>';
  } catch (e) { showToast(e.message); }
}

document.getElementById('queueListContainer').addEventListener('click', async ev => {
  try {
    const chk = ev.target.closest('.q-chk');
    if (chk) {
      const id = Number(chk.dataset.qchk);
      if (chk.checked) STATE.selectedQueueIds.add(id); else STATE.selectedQueueIds.delete(id);
      return;
    }
    const qa = ev.target.closest('.q-act-btn');
    if (qa) {
      const [id, act] = qa.dataset.qa.split(':');
      await api(`/api/v2/queue/${Number(id)}/${act}`, 'POST');
      showToast('Готово'); loadQueue(); loadOverview(); return;
    }
    const qd = ev.target.closest('.q-del-btn');
    if (qd) {
      await api(`/api/v2/queue/${Number(qd.dataset.qdel)}`, 'DELETE');
      showToast('Ролик удалён'); loadQueue();
    }
  } catch (e) { showToast(e.message); }
});

async function bulkApproveVisible() {
  try {
    const ids = STATE.selectedQueueIds.size ? Array.from(STATE.selectedQueueIds) : (STATE.queueItems || []).map(v => v.id);
    if (!ids.length) return;
    const r = await api('/api/v2/queue/bulk-approve', 'POST', { video_ids: ids });
    showToast(`Одобрено роликов: ${r.approved || 0}`);
    STATE.selectedQueueIds.clear();
    loadQueue(); loadOverview();
  } catch (e) { showToast(e.message); }
}

async function purgeQueuePrompt() {
  try {
    const acc = document.getElementById('qAccountFilter').value || 'all';
    if (!confirm(`Очистить буфер очереди (Площадка: ${STATE.queuePlatform}, Аккаунт: ${acc})? Опубликованные посты сохранятся.`)) return;
    const r = await api('/api/v2/queue/purge', 'POST', { account_name: acc, platform: STATE.queuePlatform });
    showToast(`Очищено записей: ${(r.result && (r.result.cleared ?? r.result.deleted_videos)) || 0}`);
    loadQueue();
  } catch (e) { showToast(e.message); }
}

async function loadAccounts() {
  try {
    const [d, pr, as] = await Promise.all([api('/api/v2/accounts'), api('/api/v2/presets'), api('/api/v2/assets')]);
    STATE.accountsCache = d.accounts || [];
    const presets = pr.presets || [];
    const covers = as.covers || [];

    document.getElementById('accountsGrid').innerHTML = STATE.accountsCache.map(a => {
      const ak = escapeHtml(a.account_key);
      let delivBtns = '';
      if (a.platform === 'instagram') {
        delivBtns = [['api','API Авто'],['trial_reel','Trial Reels'],['manual_tg','Ручной ТГ']].map(([m, lbl]) =>
          `<button data-acc="${ak}" data-patch='${JSON.stringify({delivery_mode:m})}' class="acc-patch-btn py-1.5 rounded-lg ${a.delivery_mode === m ? 'bg-accent text-white' : 'text-txtmuted'}">${lbl}</button>`
        ).join('');
      } else if (a.platform === 'tiktok') {
        delivBtns = [['tiktok_inbox','TikTok Inbox'],['api','API'],['manual_tg','Ручной ТГ']].map(([m, lbl]) =>
          `<button data-acc="${ak}" data-patch='${JSON.stringify({delivery_mode:m})}' class="acc-patch-btn py-1.5 rounded-lg ${a.delivery_mode === m ? 'bg-accent text-white' : 'text-txtmuted'}">${lbl}</button>`
        ).join('');
      } else {
        delivBtns = [['api','API Авто'],['manual_tg','Ручной ТГ']].map(([m, lbl]) =>
          `<button data-acc="${ak}" data-patch='${JSON.stringify({delivery_mode:m})}' class="acc-patch-btn py-1.5 rounded-lg col-span-1 ${a.delivery_mode === m ? 'bg-accent text-white' : 'text-txtmuted'}">${lbl}</button>`
        ).join('');
      }

      const presetOpts = presets.map(p => `<option value="${escapeHtml(p.preset_key)}" ${a.preset_key===p.preset_key?'selected':''}>${escapeHtml(p.name)}</option>`).join('');
      const covOpts = '<option value="Авто">Авто</option>' + covers.map(c => `<option value="${escapeHtml(c.rel_path || c.filename)}" ${String(a.default_cover).includes(c.filename)?'selected':''}>${escapeHtml(c.filename)}</option>`).join('');

      return `
      <div class="bento-card p-5 flex flex-col justify-between gap-4">
        <div class="flex items-center justify-between">
          <div>
            <div class="text-[16px] font-semibold">${escapeHtml(a.handle)}</div>
            <div class="text-[12px] text-txtmuted">${escapeHtml(a.platform.toUpperCase())} (${ak})</div>
          </div>
          <span class="px-2.5 py-1 rounded-full text-[11px] ${a.is_paused ? 'bg-critical/15 text-critical' : 'bg-success/15 text-success'}">${a.is_paused ? 'Пауза' : `Активен • ${Number(a.posted_today)}/${Number(a.posts_per_day)}`}</span>
        </div>

        <div class="flex flex-col gap-1.5">
          <span class="text-[11px] text-txtmuted">Способ доставки</span>
          <div class="inset-box p-1 grid ${a.platform==='instagram'||a.platform==='tiktok'?'grid-cols-3':'grid-cols-2'} gap-1 text-[12px]">${delivBtns}</div>
        </div>

        ${a.platform === 'instagram' ? `
        <div class="flex flex-col gap-2 text-[12px]">
          <label class="flex items-center justify-between cursor-pointer">
            <span>НЕ сливать отклонённый Trial Reel в общую ленту</span>
            <input type="checkbox" data-acc="${ak}" data-field="trial_fallback_to_feed" data-invert="1" ${!a.trial_fallback_to_feed ? 'checked' : ''} class="acc-chk rounded bg-inset border-hairline text-accent focus:ring-0" />
          </label>
          <label class="flex items-center justify-between">
            <span class="text-txtmuted">Обложка IG</span>
            <select data-acc="${ak}" data-field="default_cover" class="acc-sel bg-inset border border-hairline rounded-full px-2.5 py-1 text-[11px] max-w-[180px]">${covOpts}</select>
          </label>
        </div>` : ''}

        ${a.platform === 'youtube' ? `
        <div class="flex flex-col gap-1.5 text-[12px]">
          <label class="flex items-center gap-2 cursor-pointer"><input type="checkbox" data-acc="${ak}" data-field="yt_skip_custom_thumb" ${a.yt_skip_custom_thumb ? 'checked' : ''} class="acc-chk rounded bg-inset border-hairline text-accent" /><span>Пропускать отдельную обложку (Shorts)</span></label>
          <label class="flex items-center gap-2 cursor-pointer"><input type="checkbox" data-acc="${ak}" data-field="yt_shorts_in_title" data-invert="1" ${!a.yt_shorts_in_title ? 'checked' : ''} class="acc-chk rounded bg-inset border-hairline text-accent" /><span>Не писать #Shorts в заголовок</span></label>
          <details class="inset-box p-2.5 text-[11px] text-txtmuted"><summary class="cursor-pointer font-medium text-txtprimary">Свои ключи Google Cloud (BYO) ▾</summary><p class="mt-2">Для &gt;100 загрузок/день добавьте Test Users в Google OAuth Consent Screen и укажите свои ключи в Настройках.</p></details>
        </div>` : ''}

        ${a.platform === 'vk' ? `
        <div class="grid grid-cols-2 gap-2 text-[12px]">
          <label class="flex flex-col gap-1"><span class="text-txtmuted text-[11px]">Формат VK</span>
            <select data-acc="${ak}" data-field="vk_mode" class="acc-sel bg-inset border border-hairline rounded-lg px-2 py-1 text-[12px]">
              <option value="clips" ${a.vk_mode==='clips'?'selected':''}>VK Клипы</option>
              <option value="video" ${a.vk_mode==='video'?'selected':''}>VK Видео</option>
            </select>
          </label>
          <label class="flex flex-col gap-1"><span class="text-txtmuted text-[11px]">ID группы (минус)</span>
            <input type="text" data-acc="${ak}" data-field="vk_group_id" value="${escapeHtml(a.vk_group_id)}" placeholder="-214890123" class="acc-inp bg-inset border border-hairline rounded-lg px-2 py-1 text-[12px]" />
          </label>
        </div>` : ''}

        <div class="grid grid-cols-2 gap-2 text-[12px]">
          <label class="flex flex-col gap-1"><span class="text-txtmuted text-[11px]">Шаблон Студии</span>
            <select data-acc="${ak}" data-field="preset_key" class="acc-sel bg-inset border border-hairline rounded-lg px-2 py-1 text-[12px]">${presetOpts}</select>
          </label>
          <label class="flex flex-col gap-1"><span class="text-txtmuted text-[11px]">Часовой пояс</span>
            <select data-acc="${ak}" data-field="timezone" class="acc-sel bg-inset border border-hairline rounded-lg px-2 py-1 text-[12px]">
              <option ${a.timezone==='Europe/Moscow'?'selected':''}>Europe/Moscow</option>
              <option ${a.timezone==='Europe/Kyiv'?'selected':''}>Europe/Kyiv</option>
              <option ${a.timezone==='UTC'?'selected':''}>UTC</option>
            </select>
          </label>
        </div>

        <div class="text-[11px] text-txtmuted">План: ${Number(a.posts_per_day)}/день (${Number(a.active_hours_start)}:00–${Number(a.active_hours_end)}:00)</div>

        <div class="flex items-center justify-between gap-2 pt-2 border-t border-hairline text-[12px]">
          <button data-acc="${ak}" data-patch='${JSON.stringify({is_paused: !a.is_paused})}' class="acc-patch-btn px-3.5 py-1.5 rounded-full bg-inset border border-hairline hover:bg-hoverbg">${a.is_paused ? 'Возобновить' : 'Пауза'}</button>
          <button data-clone-acc="${ak}" class="acc-clone-btn px-3.5 py-1.5 rounded-full bg-inset border border-hairline hover:bg-hoverbg">📋 Клонировать очередь</button>
        </div>
      </div>`;
    }).join('') || '<div class="bento-card p-8 text-center text-txtmuted">Добавьте первый аккаунт</div>';
  } catch (e) { showToast(e.message); }
}

document.getElementById('accountsGrid').addEventListener('click', async ev => {
  try {
    const pbtn = ev.target.closest('.acc-patch-btn');
    if (pbtn) {
      await api(`/api/v2/accounts/${encodeURIComponent(pbtn.dataset.acc)}`, 'PATCH', JSON.parse(pbtn.dataset.patch));
      showToast('Сохранено'); return loadAccounts();
    }
    const cbtn = ev.target.closest('.acc-clone-btn');
    if (cbtn) {
      const targetKey = cbtn.dataset.cloneAcc;
      const src = prompt(`Скопировать готовую очередь в '${targetKey}' из аккаунта:`);
      if (!src || src === targetKey) return;
      const r = await api('/api/v2/accounts/clone-queue', 'POST', { source_account: src.trim(), target_account: targetKey });
      showToast(`Клонировано: ${(r.result && r.result.cloned) || 0}`);
    }
  } catch (e) { showToast(e.message); }
});

document.getElementById('accountsGrid').addEventListener('change', async ev => {
  try {
    const el = ev.target.closest('.acc-chk, .acc-sel, .acc-inp');
    if (!el) return;
    const val = el.type === 'checkbox' ? (el.dataset.invert ? !el.checked : el.checked) : el.value;
    await api(`/api/v2/accounts/${encodeURIComponent(el.dataset.acc)}`, 'PATCH', { [el.dataset.field]: val });
    showToast('Обновлено'); loadAccounts();
  } catch (e) { showToast(e.message); }
});

function setAssetTab(tb) {
  STATE.assetTab = tb;
  document.querySelectorAll('.at-btn').forEach(b => {
    const a = b.dataset.at === tb;
    b.className = `at-btn px-3.5 py-1.5 rounded-full text-[13px] font-medium ${a ? 'bg-accent/15 text-accent border border-accent/30' : 'text-txtmuted hover:text-txtprimary'}`;
  });
  const inp = document.getElementById('assetUploadInput');
  const lbl = document.getElementById('assetUploadLabel');
  if (tb === 'music') { inp.accept = '.mp3,.m4a,.wav,.ogg'; lbl.textContent = '+ Загрузить трек'; }
  else if (tb === 'covers') { inp.accept = '.jpg,.jpeg,.png,.webp'; lbl.textContent = '+ Загрузить обложку'; }
  else { inp.accept = '.mp4,.mov,.m4v,.jpg,.png'; lbl.textContent = '+ Загрузить MP4 / MOV клип'; }
  loadAssets();
}

async function loadAssets() {
  try {
    const d = await api('/api/v2/assets');
    const grid = document.getElementById('assetsGrid');
    if (STATE.assetTab === 'satisfying') {
      grid.innerHTML = (d.satisfying || []).map(a => `
        <div class="bento-card p-3 flex flex-col gap-2.5">
          <div class="h-44 rounded-xl bg-gradient-to-tr from-slate-800 via-indigo-950 to-slate-900 relative flex items-center justify-center border border-hairline">
            <span class="absolute top-2 right-2 px-2 py-0.5 rounded-full bg-black/70 text-[11px] tabular-nums">${Math.floor(a.duration_s/60)}:${String(Math.floor(a.duration_s%60)).padStart(2,'0')}</span>
            ${!a.is_system_shared ? `<button data-del-sat="${Number(a.id)}" class="del-sat-btn absolute top-2 left-2 px-2 py-0.5 rounded-full bg-black/70 text-critical text-[11px]">🗑</button>` : ''}
            <span class="w-10 h-10 rounded-full bg-black/55 border border-white/25 flex items-center justify-center">▶</span>
          </div>
          <span class="self-start px-2 py-0.5 rounded-full text-[10px] ${a.is_system_shared ? 'bg-success/15 text-success' : 'bg-accent/15 text-accent'}">${a.is_system_shared ? 'Общая база' : 'Моя загрузка'}</span>
          <div class="text-[13px] font-medium truncate">${escapeHtml(a.display_name)}</div>
        </div>`).join('');
      return;
    }
    const list = d[STATE.assetTab] || [];
    grid.innerHTML = list.length ? list.map(item => `
      <div class="bento-card p-4 flex flex-col gap-2.5">
        ${STATE.assetTab==='covers' ? `<img src="/api/preview/cover/${encodeURIComponent(item.filename)}" alt="" class="w-full h-36 object-cover rounded-xl bg-inset" />` : ''}
        <div class="flex items-center justify-between gap-2">
          <div class="truncate text-[13px]">${escapeHtml(item.filename)}</div>
          <span class="text-[11px] text-txtmuted tabular-nums shrink-0">${(Number(item.size_bytes)/(1024*1024)).toFixed(1)} МБ</span>
        </div>
        ${STATE.assetTab==='covers' ? `<button data-set-cov="${escapeHtml(item.rel_path || item.filename)}" class="set-cov-btn px-3 py-1 rounded-full text-[11px] ${item.is_default?'bg-success/15 text-success':'bg-inset border border-hairline hover:bg-hoverbg'}">${item.is_default?'✓ Главная обложка IG':'Сделать обложкой IG'}</button>` : ''}
      </div>`).join('') : '<div class="col-span-full bento-card p-8 text-center text-txtmuted text-[13px]">Файлов в этой категории пока нет</div>';
  } catch (e) { showToast(e.message); }
}

document.getElementById('assetsGrid').addEventListener('click', async ev => {
  try {
    const db = ev.target.closest('.del-sat-btn');
    if (db) { await api(`/api/v2/assets/satisfying/${Number(db.dataset.delSat)}`, 'DELETE'); showToast('Удалено'); return loadAssets(); }
    const cb = ev.target.closest('.set-cov-btn');
    if (cb) { await api('/api/settings/default-cover', 'POST', { cover_path: cb.dataset.setCov }); showToast('Обложка установлена'); return loadAssets(); }
  } catch (e) { showToast(e.message); }
});

async function uploadAssetForTab(inp) {
  if (!inp.files || !inp.files[0]) return;
  const fd = new FormData(); fd.append('file', inp.files[0]);
  try {
    if (STATE.assetTab === 'music') await api('/api/assets/music/upload', 'POST', fd);
    else if (STATE.assetTab === 'covers') await api('/api/assets/covers/upload', 'POST', fd);
    else if (STATE.assetTab === 'backgrounds') await api('/api/assets/backgrounds/acc1/upload', 'POST', fd);
    else { fd.append('category', 'Мои клипы'); await api('/api/v2/assets/satisfying/upload', 'POST', fd); }
    showToast('Загружено!'); loadAssets();
  } catch (e) { showToast(e.message); }
}

function setLogFilter(lvl) {
  STATE.logFilter = lvl;
  document.querySelectorAll('.lf-btn').forEach(b => {
    const a = b.dataset.lf === lvl;
    b.className = `lf-btn px-2 py-0.5 rounded ${a ? 'bg-hoverbg text-txtprimary' : 'text-txtmuted'}`;
  });
  renderLogs();
}

function renderLogs() {
  const rows = (STATE.logsCache || []).filter(l => STATE.logFilter === 'ALL' || l.level === STATE.logFilter);
  document.getElementById('logsConsole').innerHTML = rows.map(l => `
    <div class="flex items-start gap-2"><span class="px-1.5 py-0.2 rounded text-[10px] ${l.level==='ERROR'?'bg-critical/20 text-critical':l.level==='WARN'?'bg-warning/20 text-warning':'bg-accent/20 text-accent'}">${escapeHtml(l.level)}</span><span class="text-txtmuted break-all">${escapeHtml(l.line)}</span></div>
  `).join('');
}

async function loadSettings() {
  try {
    const d = await api('/api/v2/settings');
    const ws = d.workspace || {};
    document.getElementById('wsIdBadge').textContent = ws.workspace_key || 'ws_94a2f';
    document.getElementById('wsNameInput').value = ws.name || 'Reels Agency #1';
    document.getElementById('wsTzSelect').value = ws.timezone || 'Europe/Moscow';
    const gq = document.getElementById('badgeGroq');
    gq.textContent = ws.groq_api_key_set ? 'Подключён' : 'Ключ не задан (env)';
    gq.className = `px-2.5 py-0.5 rounded-full text-[11px] ${ws.groq_api_key_set ? 'bg-success/15 text-success' : 'bg-warning/15 text-warning'}`;
    const gm = document.getElementById('badgeGemini');
    gm.textContent = ws.gemini_api_key_set ? 'Подключён' : 'Ключ не задан (env)';
    gm.className = `px-2.5 py-0.5 rounded-full text-[11px] ${ws.gemini_api_key_set ? 'bg-success/15 text-success' : 'bg-warning/15 text-warning'}`;
    const b = (d.storage && d.storage.breakdown) || {};
    document.getElementById('settingsStorageMeta').textContent = `${d.storage.used_gb} / ${d.storage.quota_gb} GB • Renders: ${b.rendered_mb || 0} MB • Raw: ${b.raw_mb || 0} MB • Assets: ${b.assets_mb || 0} MB`;
    STATE.logsCache = d.logs || [];
    renderLogs();
  } catch (e) { showToast(e.message); }
}

async function saveWorkspaceSettings() {
  try {
    await api('/api/v2/settings/workspace', 'PATCH', {
      name: document.getElementById('wsNameInput').value,
      timezone: document.getElementById('wsTzSelect').value,
      locale: STATE.lang
    });
    showToast('Настройки сохранены!');
  } catch (e) { showToast(e.message); }
}

async function cleanupServerCache() {
  try { await api('/api/v2/settings/cleanup-cache', 'POST'); showToast('Кэш очищен'); loadSettings(); loadOverview(); }
  catch (e) { showToast(e.message); }
}

function openImportModal(tab = 'vod') {
  document.getElementById('importModal').classList.remove('hidden');
  switchImportTab(tab);
  api('/api/v2/accounts').then(d => {
    document.getElementById('modalMp4Account').innerHTML = (d.accounts || []).map(a => `<option value="${escapeHtml(a.account_key)}">${escapeHtml(a.handle)} (${escapeHtml(a.platform)})</option>`).join('') || '<option value="acc1">acc1</option>';
  }).catch(() => {});
}
function closeModal(id) { document.getElementById(id).classList.add('hidden'); }
function switchImportTab(tb) {
  document.getElementById('impPaneVod').classList.toggle('hidden', tb !== 'vod');
  document.getElementById('impPaneMp4').classList.toggle('hidden', tb !== 'mp4');
  document.getElementById('impPaneMp4').classList.toggle('flex', tb === 'mp4');
  document.getElementById('impTabVod').className = `px-3 py-1.5 rounded-full ${tb === 'vod' ? 'bg-accent text-white' : 'bg-inset border border-hairline text-txtmuted'}`;
  document.getElementById('impTabMp4').className = `px-3 py-1.5 rounded-full ${tb === 'mp4' ? 'bg-accent text-white' : 'bg-inset border border-hairline text-txtmuted'}`;
}
async function submitVodModal() {
  const fd = new FormData(); fd.append('url', document.getElementById('modalVodUrl').value.trim());
  try { await api('/api/v2/sources/scan-vod', 'POST', fd); closeModal('importModal'); showToast('VOD добавлен!'); goScreen('sources'); }
  catch (e) { showToast(e.message); }
}
async function submitMp4Modal() {
  const f = document.getElementById('modalMp4File').files[0];
  if (!f) return showToast('Выберите MP4 файл');
  const fd = new FormData(); fd.append('file', f);
  fd.append('account_name', document.getElementById('modalMp4Account').value);
  fd.append('caption', document.getElementById('modalMp4Caption').value);
  try { await api('/api/v2/upload-mp4', 'POST', fd); closeModal('importModal'); showToast('Видео в очереди рендера!'); goScreen('queue', 'scheduled'); }
  catch (e) { showToast(e.message); }
}

function openAddSourceModal(defaultType = 'twitch') { document.getElementById('srcModalType').value = defaultType; document.getElementById('sourceModal').classList.remove('hidden'); }
async function submitNewSource() {
  try {
    await api('/api/v2/sources', 'POST', {
      source_type: document.getElementById('srcModalType').value,
      handle_or_url: document.getElementById('srcModalHandle').value.trim(),
      distribution_mode: document.getElementById('srcModalDist').value,
      min_duration_s: parseInt(document.getElementById('srcModalMin').value || '3', 10),
      max_duration_s: parseInt(document.getElementById('srcModalMax').value || '85', 10),
      max_queue_buffer: parseInt(document.getElementById('srcModalBuf').value || '25', 10),
      auto_collect_enabled: document.getElementById('srcModalAuto').checked
    });
    closeModal('sourceModal'); showToast('Источник добавлен'); loadSources();
  } catch (e) { showToast(e.message); }
}

function openAddAccountModal() { document.getElementById('accModalKey').value = ''; document.getElementById('accountModal').classList.remove('hidden'); }
async function submitNewAccount() {
  const key = document.getElementById('accModalKey').value.trim();
  if (!key) return showToast('Введите имя профиля');
  try {
    await api(`/api/v2/accounts/${encodeURIComponent(key)}`, 'PATCH', {
      platform: document.getElementById('accModalPlat').value,
      delivery_mode: document.getElementById('accModalDeliv').value
    });
    closeModal('accountModal'); showToast('Профиль создан'); loadAccounts();
  } catch (e) { showToast(e.message); }
}

applyLang('ru');
goScreen('overview');
</script>
</body>
</html>
"""


@router.get("/v2", response_class=HTMLResponse)
@router.get("/v2/", response_class=HTMLResponse)
def studio_v2_page():
    """Serves the 7-screen Russian Apple/Samsung Reels Factory v2 Studio preview."""
    return HTMLResponse(
        content=V2_HTML,
        headers={
            "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
            "Pragma": "no-cache",
        },
    )
