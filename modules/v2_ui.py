"""Reels Factory v2 Pro Studio Web UI (GET /v2) — 7 Screens in Apple/Samsung Dark Bento Style.

Russian-first, beginner-friendly 4-step workflow, full RU | EN i18n parity,
honest Live vs Coming-Soon indicators, live 9:16 video previews, strict XSS & race protection.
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
    html.dark input:not(.bg-transparent):not([type="checkbox"]):not([type="color"]):not([type="range"]):not([type="file"]),
    html.dark select,
    html.dark textarea { background-color: #0B0D12 !important; color: #F5F5F7 !important; border-color: rgba(255,255,255,0.12) !important; }
    html.dark input.bg-transparent { background-color: transparent !important; color: #F5F5F7 !important; }
    .screen-pane { display: none; }
    .screen-pane.active { display: flex; flex-direction: column; gap: 22px; }
    #scr-studio .studio-circle-only.hidden,
    #scr-studio .studio-stream-only.hidden,
    #queueCalendarWrap.hidden,
    #queueListContainer.hidden,
    #calUnscheduledStrip.hidden,
    #phoneCirclePreview.hidden,
    #phoneGamingView.hidden,
    #phoneTalknetView.hidden,
    #phoneSlimeView.hidden,
    #streamSourceDiagram.hidden { display: none !important; }
    ::-webkit-scrollbar { width: 6px; height: 6px; }
    ::-webkit-scrollbar-thumb { background: rgba(255,255,255,0.14); border-radius: 999px; }
  </style>
</head>
<body class="bg-canvas text-txtprimary antialiased min-h-screen flex">

  <!-- Desktop Left Sidebar (272px fixed, scrollable on short screens) -->
  <aside class="hidden lg:flex fixed top-0 left-0 h-screen w-[272px] bg-sidebar border-r border-hairline flex-col justify-between p-5 z-40 overflow-y-auto">
    <div class="flex flex-col gap-5 min-w-0">
      <div class="flex items-center justify-between px-1 gap-2">
        <div class="flex items-center gap-2.5 min-w-0">
          <div class="w-8 h-8 shrink-0 rounded-xl bg-accent/15 border border-accent/40 flex items-center justify-center text-accent">
            <span class="material-symbols-outlined">movie_edit</span>
          </div>
          <span class="text-[17px] font-semibold tracking-tight truncate">Reels Factory</span>
        </div>
        <span class="shrink-0 px-2 py-0.5 rounded-full bg-hoverbg border border-hairline text-[11px] font-medium text-txtmuted">PRO</span>
      </div>

      <nav class="flex flex-col gap-1 min-w-0" id="desktopNav">
        <button data-nav="overview" onclick="goScreen('overview')" class="nav-item flex items-center justify-between gap-2 px-3 py-2.5 rounded-xl text-[13px] font-medium transition-all text-left">
          <span class="flex items-center gap-2.5 min-w-0"><span class="material-symbols-outlined shrink-0">dashboard</span><span class="truncate" data-i18n="nav_overview">Обзор</span></span>
        </button>
        <button data-nav="sources" onclick="goScreen('sources')" class="nav-item flex items-center justify-between gap-2 px-3 py-2.5 rounded-xl text-[13px] font-medium transition-all text-left">
          <span class="flex items-center gap-2.5 min-w-0"><span class="material-symbols-outlined shrink-0">content_cut</span><span class="truncate" data-i18n="nav_sources">Источники</span></span>
          <span id="navLiveBadge" class="shrink-0 whitespace-nowrap flex items-center gap-1 px-2 py-0.5 rounded-full bg-inset border border-hairline text-txtmuted text-[10px] tabular-nums"><span id="navLiveDot" class="w-1.5 h-1.5 rounded-full bg-txtmuted"></span><span>0 Live</span></span>
        </button>
        <button data-nav="studio" onclick="goScreen('studio')" class="nav-item flex items-center justify-between gap-2 px-3 py-2.5 rounded-xl text-[13px] font-medium transition-all text-left">
          <span class="flex items-center gap-2.5 min-w-0"><span class="material-symbols-outlined shrink-0">style</span><span class="truncate" data-i18n="nav_studio">Студия макетов</span></span>
        </button>
        <button data-nav="queue" onclick="goScreen('queue')" class="nav-item flex items-center justify-between gap-2 px-3 py-2.5 rounded-xl text-[13px] font-medium transition-all text-left">
          <span class="flex items-center gap-2.5 min-w-0"><span class="material-symbols-outlined shrink-0">calendar_month</span><span class="truncate" data-i18n="nav_queue">Очередь постов</span></span>
          <span id="navQueueBadge" class="hidden shrink-0 px-2 py-0.5 rounded-full bg-hoverbg text-txtmuted text-[11px] tabular-nums">0</span>
        </button>
        <button data-nav="accounts" onclick="goScreen('accounts')" class="nav-item flex items-center justify-between gap-2 px-3 py-2.5 rounded-xl text-[13px] font-medium transition-all text-left">
          <span class="flex items-center gap-2.5 min-w-0"><span class="material-symbols-outlined shrink-0">share</span><span class="truncate" data-i18n="nav_accounts">Аккаунты</span></span>
        </button>
        <button data-nav="assets" onclick="goScreen('assets')" class="nav-item flex items-center justify-between gap-2 px-3 py-2.5 rounded-xl text-[13px] font-medium transition-all text-left">
          <span class="flex items-center gap-2.5 min-w-0"><span class="material-symbols-outlined shrink-0">folder_open</span><span class="truncate" data-i18n="nav_assets">Ассеты и фоны</span></span>
        </button>
        <button data-nav="settings" onclick="goScreen('settings')" class="nav-item flex items-center justify-between gap-2 px-3 py-2.5 rounded-xl text-[13px] font-medium transition-all text-left">
          <span class="flex items-center gap-2.5 min-w-0"><span class="material-symbols-outlined shrink-0">settings</span><span class="truncate" data-i18n="nav_settings">Настройки</span></span>
        </button>
      </nav>
    </div>

    <div class="flex flex-col gap-2.5 pt-4">
      <a href="/" class="text-[12px] text-txtmuted hover:text-txtprimary px-2 flex items-center gap-1.5">
        <span class="material-symbols-outlined" style="font-size:15px;">arrow_back</span>
        <span data-i18n="legacy_link">Классическая студия (/)</span>
      </a>
      <div class="p-3.5 rounded-2xl bg-elevated border border-hairline flex flex-col gap-2.5">
        <div class="flex items-center justify-between text-[11px] text-txtmuted">
          <span class="flex items-center gap-1.5"><span class="material-symbols-outlined" style="font-size:15px;">storage</span><span id="sideStorageTxt" class="tabular-nums">0 / 0.5 GB</span></span>
          <span id="sideStoragePct" class="tabular-nums text-txtprimary">1%</span>
        </div>
        <div class="w-full h-1.5 rounded-full bg-inset overflow-hidden">
          <div id="sideStorageBar" class="h-full bg-accent rounded-full transition-all" style="width:2%"></div>
        </div>
        <button id="sideTgBotPill" onclick="goScreen('settings')" class="flex items-center justify-center gap-1.5 px-2.5 py-1.5 rounded-full bg-inset border border-hairline text-txtmuted text-[11px] whitespace-nowrap hover:bg-hoverbg">
          <span class="material-symbols-outlined" style="font-size:14px;">smart_toy</span>
          <span id="sideTgBotTxt" data-i18n="tg_bot_checking">Проверка бота...</span>
        </button>
      </div>
    </div>
  </aside>

  <!-- Main Workspace -->
  <div class="flex-1 flex flex-col min-h-screen lg:pl-[272px] pb-20 lg:pb-8 w-full min-w-0">
    <!-- Top Frosted Header Bar -->
    <header class="sticky top-0 h-16 px-3 sm:px-4 lg:px-8 flex items-center justify-between gap-2 bg-elevated/80 backdrop-blur-md border-b border-hairline z-30">
      <div class="flex items-center gap-3 min-w-0">
        <div class="flex items-center gap-2 text-[13px] font-medium min-w-0">
          <span class="text-txtmuted hidden sm:inline shrink-0">Reels Factory PRO</span>
          <span class="text-txtmuted hidden sm:inline shrink-0">/</span>
          <span id="topBreadcrumb" class="text-txtprimary truncate">Обзор</span>
        </div>
        <div id="workerPill" class="hidden md:flex items-center gap-2 px-3 py-1 rounded-full bg-inset border border-hairline text-[11px] text-txtmuted tabular-nums shrink-0">
          <span id="workerDot" class="w-2 h-2 rounded-full bg-success"></span>
          <span id="workerTxt">Воркер: готов</span>
        </div>
      </div>

      <div class="flex items-center gap-1.5 sm:gap-2 shrink-0">
        <div class="flex items-center p-0.5 rounded-full bg-inset border border-hairline text-[11px] font-medium">
          <button onclick="setLang('ru')" id="langBtnRu" class="px-2 sm:px-2.5 py-1 rounded-full transition-all">RU</button>
          <button onclick="setLang('en')" id="langBtnEn" class="px-2 sm:px-2.5 py-1 rounded-full transition-all">EN</button>
        </div>
        <button id="autopilotBtn" onclick="toggleAutopilot()" class="flex items-center gap-1.5 px-2.5 sm:px-3 py-1.5 rounded-full bg-success/10 border border-success/25 text-success text-[12px] font-medium hover:bg-hoverbg transition-all whitespace-nowrap">
          <span id="autopilotDot" class="w-2 h-2 rounded-full bg-success shrink-0"></span>
          <span id="autopilotTxt" class="hidden sm:inline">Автопилот: ВКЛ</span>
          <span id="autopilotTxtMob" class="sm:hidden">Авто</span>
        </button>
        <button onclick="goScreen('settings')" aria-label="Settings" class="hidden sm:flex w-9 h-9 rounded-full items-center justify-center text-txtmuted hover:bg-hoverbg hover:text-txtprimary transition-all">
          <span class="material-symbols-outlined">settings</span>
        </button>
        <div class="relative">
          <button id="notifBtn" onclick="toggleNotifPopover()" aria-label="Notifications" class="relative w-9 h-9 rounded-full flex items-center justify-center text-txtmuted hover:bg-hoverbg hover:text-txtprimary transition-all">
            <span class="material-symbols-outlined">notifications</span>
            <span id="notifDot" class="hidden absolute top-2 right-2 w-2 h-2 rounded-full bg-warning"></span>
          </button>
          <div id="notifPopover" class="hidden fixed inset-x-3 top-16 sm:inset-x-auto sm:top-full sm:right-0 sm:mt-2 sm:w-96 bento-card p-4 shadow-2xl z-50 flex flex-col gap-2.5">
            <div class="flex items-center justify-between text-[13px] font-semibold">
              <span data-i18n="notif_title">События и уведомления</span>
              <button onclick="document.getElementById('notifPopover').classList.add('hidden')" class="text-txtmuted hover:text-txtprimary text-[12px]">✕</button>
            </div>
            <div id="notifList" class="flex flex-col gap-2 max-h-72 overflow-y-auto text-[12px]"></div>
          </div>
        </div>
        <button onclick="openImportModal('mp4')" class="px-3 sm:px-4 py-2 rounded-full bg-accent hover:bg-blue-500 text-white text-[12px] sm:text-[13px] font-medium transition-all whitespace-nowrap">
          <span class="sm:hidden">+ MP4</span>
          <span class="hidden sm:inline" data-i18n="btn_add_content">+ Добавить контент</span>
        </button>
      </div>
    </header>

    <main class="flex-1 p-4 lg:p-8 max-w-[1440px] w-full mx-auto min-w-0">

      <!-- ==================== SCREEN 1: OVERVIEW ==================== -->
      <section id="scr-overview" class="screen-pane active">
        <div class="flex flex-col sm:flex-row sm:items-end justify-between gap-2">
          <div>
            <h1 class="text-[28px] font-semibold tracking-tight" data-i18n="h1_overview">Обзор фермы</h1>
            <p class="text-[13px] text-txtmuted mt-0.5" data-i18n="sub_overview">Состояние конвейера «источники → оформление 9:16 → очередь и публикация» на сегодня</p>
          </div>
          <div class="flex items-center gap-3">
            <button onclick="toggleWorkflowGuide()" id="btnToggleGuide" class="text-[12px] text-accent hover:underline" data-i18n="btn_guide_toggle">Как это работает?</button>
            <span id="liveClock" class="text-[12px] text-txtmuted tabular-nums"></span>
          </div>
        </div>

        <!-- Always Clear 4-Step Pipeline Stepper -->
        <div id="workflowGuideCard" class="bento-card p-5 border-accent/25 bg-gradient-to-br from-accent/5 to-transparent">
          <div class="flex flex-wrap items-center justify-between gap-2 mb-3.5">
            <div class="flex items-center gap-2">
              <span class="px-2 py-0.5 rounded-full bg-accent/15 text-accent text-[11px] font-semibold" data-i18n="guide_badge">СХЕМА РАБОТЫ</span>
              <span class="text-[14px] font-semibold" data-i18n="guide_title">Как видео попадают от источников в соцсети за 4 шага</span>
            </div>
            <button onclick="toggleWorkflowGuide()" class="text-[12px] text-txtmuted hover:text-txtprimary" data-i18n="hide">Скрыть</button>
          </div>
          <div class="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-3 text-[12px]">
            <button onclick="goScreen('sources', 'tg')" class="inset-box p-3.5 text-left hover:bg-hoverbg transition-all flex flex-col gap-1.5">
              <div class="flex items-center justify-between gap-2"><span class="font-semibold text-txtprimary" data-i18n="g_s1_t">1. Источники видео</span><span class="px-1.5 py-0.5 rounded-full bg-success/15 text-success text-[10px] shrink-0" data-i18n="badge_live_now">Работает</span></div>
              <p class="text-txtmuted leading-snug" data-i18n="g_s1_d">ТГ-каналы с кружками и загрузка своих MP4 работают уже сейчас. Авто-нарезка стримов Twitch/Kick появится позже.</p>
            </button>
            <button onclick="goScreen('studio')" class="inset-box p-3.5 text-left hover:bg-hoverbg transition-all flex flex-col gap-1.5">
              <div class="flex items-center justify-between gap-2"><span class="font-semibold text-txtprimary" data-i18n="g_s2_t">2. Студия макетов</span><span class="px-1.5 py-0.5 rounded-full bg-success/15 text-success text-[10px] shrink-0" data-i18n="badge_live_now">Работает</span></div>
              <p class="text-txtmuted leading-snug" data-i18n="g_s2_d">Оформление кружков на фоне 9:16 рендерится вживую, а режимы сплит/авто-фокус/залипалка можно протестировать в конструкторе.</p>
            </button>
            <button onclick="goScreen('queue')" class="inset-box p-3.5 text-left hover:bg-hoverbg transition-all flex flex-col gap-1.5">
              <div class="flex items-center justify-between gap-2"><span class="font-semibold text-txtprimary" data-i18n="g_s3_t">3. Очередь и проверка</span><span class="px-1.5 py-0.5 rounded-full bg-success/15 text-success text-[10px] shrink-0" data-i18n="badge_live_now">Работает</span></div>
              <p class="text-txtmuted leading-snug" data-i18n="g_s3_d">Здесь лежат ВСЕ ролики: в работе, на проверке, в расписании и готовые для ручной выкладки через Телеграм.</p>
            </button>
            <button onclick="goScreen('accounts')" class="inset-box p-3.5 text-left hover:bg-hoverbg transition-all flex flex-col gap-1.5">
              <div class="flex items-center justify-between gap-2"><span class="font-semibold text-txtprimary" data-i18n="g_s4_t">4. Аккаунты и выкладка</span><span class="px-1.5 py-0.5 rounded-full bg-success/15 text-success text-[10px] shrink-0" data-i18n="badge_live_now">Работает</span></div>
              <p class="text-txtmuted leading-snug" data-i18n="g_s4_d">Подключите Instagram (API / Trial Reels), YouTube Shorts, VK или выберите Ручной ТГ без автоматических публикаций.</p>
            </button>
          </div>
        </div>

        <!-- Honest Live-First Quick Action Bar -->
        <div class="bento-card p-5 lg:p-6 flex flex-col gap-3">
          <div class="flex flex-wrap items-center gap-2.5">
            <button onclick="openImportModal('mp4')" class="px-5 py-2.5 rounded-full bg-accent hover:bg-blue-500 text-white text-[13px] font-medium transition-all" data-i18n="btn_upload_mp4">⬆️ Загрузить свой MP4</button>
            <button onclick="collectTgNow()" class="px-4 py-2.5 rounded-full bg-success/15 border border-success/30 hover:bg-success/25 text-success text-[13px] font-medium transition-all" data-i18n="btn_scan_tg">⚡ Собрать кружки ТГ</button>
            <button onclick="goScreen('sources', 'tg')" class="px-4 py-2.5 rounded-full bg-inset border border-hairline hover:bg-hoverbg text-txtmuted hover:text-txtprimary text-[13px] font-medium transition-all" data-i18n="btn_manage_tg">Мои ТГ-каналы →</button>
          </div>
          <div class="flex flex-col lg:flex-row items-stretch lg:items-center gap-2.5 pt-2 border-t border-hairline">
            <div class="flex-1 flex items-center gap-3 px-4 py-2 inset-box focus-within:border-accent">
              <span class="material-symbols-outlined text-txtmuted">link</span>
              <input id="quickVodUrl" type="url" data-i18n-ph="ph_quick_vod" class="w-full bg-transparent border-0 p-0 text-[13px] text-txtprimary placeholder:text-txtmuted focus:ring-0" placeholder="Сохранить ссылку Twitch / Kick / YouTube (авто-нарезка скоро)..." />
            </div>
            <button onclick="quickScanVod()" class="px-4 py-2 rounded-full bg-inset border border-hairline hover:bg-hoverbg text-[12px] text-txtmuted hover:text-txtprimary font-medium transition-all whitespace-nowrap" data-i18n="btn_find_highlights">Сохранить VOD-ссылку</button>
          </div>
        </div>

        <div class="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-5">
          <div onclick="goScreen('sources', 'streamers')" class="bento-card p-5 cursor-pointer hover:bg-hoverbg/60 transition-all flex flex-col justify-between gap-3">
            <span class="text-[13px] text-txtmuted" data-i18n="kpi_highlights">Моменты со стримов</span>
            <div id="kpiHighlights" class="text-[32px] font-semibold tabular-nums">0</div>
            <span class="text-[12px] text-accent font-medium" data-i18n="kpi_open_triage">Отбор моментов →</span>
          </div>
          <div onclick="goScreen('queue', 'needs_review')" class="bento-card p-5 cursor-pointer hover:bg-hoverbg/60 transition-all flex flex-col justify-between gap-3">
            <span class="text-[13px] text-txtmuted" data-i18n="kpi_review">Готово на проверку</span>
            <div id="kpiReview" class="text-[32px] font-semibold tabular-nums">0</div>
            <span class="text-[12px] text-accent font-medium" data-i18n="kpi_open_queue">Перейти в очередь →</span>
          </div>
          <div onclick="goScreen('queue', 'scheduled')" class="bento-card p-5 cursor-pointer hover:bg-hoverbg/60 transition-all flex flex-col justify-between gap-3">
            <span class="text-[13px] text-txtmuted" data-i18n="kpi_scheduled">Запланировано сегодня</span>
            <div id="kpiScheduled" class="text-[32px] font-semibold tabular-nums">0 / 12</div>
            <span id="kpiSchedBreakdown" class="text-[12px] text-txtmuted tabular-nums">IG: 0 • YT: 0 • ТГ: 0</span>
          </div>
          <div onclick="goScreen('sources', 'tg')" class="bento-card p-5 cursor-pointer hover:bg-hoverbg/60 transition-all flex flex-col justify-between gap-3">
            <span class="text-[13px] text-txtmuted" data-i18n="kpi_sources">Активные источники</span>
            <div id="kpiSources" class="text-[28px] font-semibold tabular-nums whitespace-nowrap">0 Live • 0 ТГ</div>
            <span id="kpiSourcesSub" class="inline-flex items-center gap-1.5 text-[12px] text-txtmuted"><span id="kpiSourcesDot" class="w-1.5 h-1.5 rounded-full bg-txtmuted"></span><span id="kpiSourcesSubTxt">—</span></span>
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

      <!-- ==================== SCREEN 2: SOURCES & HIGHLIGHTS ==================== -->
      <section id="scr-sources" class="screen-pane">
        <div class="flex flex-col sm:flex-row sm:items-end justify-between gap-3">
          <div>
            <h1 class="text-[28px] font-semibold tracking-tight" data-i18n="h1_sources">Источники видео и отбор моментов</h1>
            <p class="text-[13px] text-txtmuted mt-0.5" data-i18n="sub_sources">Откуда система берёт исходники: Telegram-каналы с кружками (работает) или стримеры Twitch / Kick / YouTube (скоро)</p>
          </div>
          <div class="flex flex-wrap items-center gap-2 self-start">
            <button onclick="collectTgNow()" class="px-4 py-2 rounded-full bg-success/15 border border-success/30 hover:bg-success/25 text-success text-[12px] font-medium whitespace-nowrap" data-i18n="btn_collect_tg_short">⚡ Собрать кружки</button>
            <button onclick="openImportModal('mp4')" class="px-4 py-2 rounded-full bg-inset border border-hairline hover:bg-hoverbg text-[12px] font-medium whitespace-nowrap" data-i18n="btn_mp4_short">⬆️ Загрузить MP4</button>
            <button onclick="openAddSourceModal()" class="px-4 py-2 rounded-full bg-accent hover:bg-blue-500 text-white text-[13px] font-medium flex items-center gap-1.5 whitespace-nowrap">
              <span class="material-symbols-outlined" style="font-size:17px;">add_link</span>
              <span data-i18n="btn_add_source">+ Добавить источник</span>
            </button>
          </div>
        </div>

        <div class="flex flex-wrap items-center justify-between gap-3">
          <div class="inline-flex p-1 rounded-full bg-elevated border border-hairline">
            <button id="srcTabTg" onclick="switchSourceMode('tg')" class="px-4 py-1.5 rounded-full text-[13px] font-medium transition-all" data-i18n="tab_tg_channels">⭕ Telegram-каналы (Работает)</button>
            <button id="srcTabStreamers" onclick="switchSourceMode('streamers')" class="px-4 py-1.5 rounded-full text-[13px] font-medium transition-all" data-i18n="tab_streamers">🎮 Стримеры и VOD (Скоро)</button>
          </div>
          <div id="triageFilterGroup" class="hidden flex items-center gap-2">
            <button onclick="toggleCandFilter('all')" id="cfAll" class="px-3 py-1 rounded-full text-[12px] font-medium bg-accent text-white" data-i18n="flt_all">Все</button>
            <button onclick="toggleCandFilter('unique')" id="cfUnique" class="px-3 py-1 rounded-full text-[12px] font-medium bg-elevated border border-hairline text-txtmuted hover:text-txtprimary" data-i18n="flt_unique">Без дублей</button>
            <button onclick="toggleCandFilter('quiet')" id="cfQuiet" class="px-3 py-1 rounded-full text-[12px] font-medium bg-elevated border border-hairline text-txtmuted hover:text-txtprimary" data-i18n="flt_quiet">🤫 Тихие моменты</button>
          </div>
        </div>

        <div id="srcPaneTg" class="flex flex-col gap-5">
          <div class="inset-box p-4 border-success/30 bg-success/5 flex flex-wrap items-center justify-between gap-3 text-[12px]">
            <div class="flex items-start gap-2.5">
              <span class="px-2 py-0.5 rounded-full bg-success/15 text-success font-semibold shrink-0" data-i18n="src_tg_live_badge">🟢 Работает сейчас</span>
              <span class="text-txtmuted leading-relaxed" data-i18n="src_tg_live_desc">Подключённые публичные @каналы автоматически синхронизируются со сборщиком. Нажмите «Запустить сбор» или включите Автопилот — новые кружки сразу попадут в рендер 9:16 и «Очередь постов».</span>
            </div>
            <button onclick="collectTgNow()" class="px-3.5 py-1.5 rounded-full bg-success text-black font-semibold text-[12px] shrink-0" data-i18n="btn_run_collect_now">⚡ Запустить сбор</button>
          </div>
          <div class="bento-card p-5 flex flex-col gap-4">
            <div class="flex flex-wrap items-center justify-between gap-3">
              <div>
                <h2 class="text-[16px] font-medium" data-i18n="tg_donors_title">Подключённые Telegram-каналы</h2>
                <p class="text-[12px] text-txtmuted" data-i18n="tg_donors_sub">Автоматический сбор видеокружков с защитой от переполнения диска и повторов</p>
              </div>
              <button onclick="openAddSourceModal('tg_channel')" class="px-4 py-2 rounded-full bg-accent text-white text-[12px] font-medium" data-i18n="btn_add_tg">+ Добавить ТГ-канал</button>
            </div>
            <div id="tgChannelsList" class="flex flex-col gap-3"></div>
          </div>
        </div>

        <div id="srcPaneStreamers" class="hidden flex-col gap-5">
          <div class="inset-box p-4 border-warning/30 bg-warning/5 flex flex-wrap items-center justify-between gap-3 text-[12px]">
            <div class="flex items-start gap-2.5">
              <span class="px-2 py-0.5 rounded-full bg-warning/15 text-warning font-semibold shrink-0" data-i18n="src_vod_demo_badge">🟡 Демо-предпросмотр • Скоро</span>
              <span class="text-txtmuted leading-relaxed" data-i18n="src_vod_demo_desc">Вы уже можете сохранять стримеров и ссылки на записи (VOD) и тестировать отбор хайлайтов. Ниже показано, как система разбирает 4-часовой стрим шаг за шагом; реальная загрузка с Twitch/Kick включится вместе с сервером авто-нарезки.</span>
            </div>
          </div>

          <div id="vodPipelineCard" class="bento-card p-5 flex flex-col gap-4 border-accent/20">
            <div class="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h3 class="text-[15px] font-semibold" data-i18n="vod_pipe_title">⚙️ Как обрабатывается ссылка на стрим / VOD</h3>
                <p id="vodPipeActiveUrl" class="text-[12px] text-txtmuted mt-0.5">Пример: twitch.tv/streamer/videos/21849012 • Длительность: 4ч 18м (16:9 1080p)</p>
              </div>
              <div class="flex items-center gap-2 text-[11px]">
                <span class="px-2.5 py-1 rounded-full bg-inset border border-hairline text-txtmuted" data-i18n="vod_route_lbl">Рассылка: Кросс-пост YouTube + IG + VK</span>
              </div>
            </div>
            <div class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-2.5 text-[11px]">
              <div class="inset-box p-3 flex flex-col gap-1 border-accent/25">
                <div class="font-semibold text-accent" data-i18n="vp_s1_t">1. Сканирование VOD</div>
                <div class="text-txtmuted leading-snug" data-i18n="vp_s1_d">Читаем длину записи (4ч+), FPS и положение веб-камеры 16:9.</div>
              </div>
              <div class="inset-box p-3 flex flex-col gap-1 border-accent/25">
                <div class="font-semibold text-accent" data-i18n="vp_s2_t">2. Пики + Тихие</div>
                <div class="text-txtmuted leading-snug" data-i18n="vp_s2_d">Ищем взрыв чата ×2.5+. «Тихие моменты» ловят клатчи без крика.</div>
              </div>
              <div class="inset-box p-3 flex flex-col gap-1 border-accent/25">
                <div class="font-semibold text-accent" data-i18n="vp_s3_t">3. AI-оценка сцен</div>
                <div class="text-txtmuted leading-snug" data-i18n="vp_s3_d">Расшифровка речи + отбор 8–15 сцен с завязкой 0–3с и финалом.</div>
              </div>
              <div class="inset-box p-3 flex flex-col gap-1 border-success/25">
                <div class="font-semibold text-success" data-i18n="vp_s4_t">4. Без дублей</div>
                <div class="text-txtmuted leading-snug" data-i18n="vp_s4_d">Сверка с базой выложенных клипов; при совпадении сдвиг ±3с.</div>
              </div>
              <div class="inset-box p-3 flex flex-col gap-1 border-success/25">
                <div class="font-semibold text-success" data-i18n="vp_s5_t">5. Нарезка 9:16</div>
                <div class="text-txtmuted leading-snug" data-i18n="vp_s5_d">Склейка по шаблону Студии → рассылка в YouTube / IG / VK.</div>
              </div>
            </div>
          </div>

          <div class="flex items-center justify-between">
            <h3 class="text-[14px] font-semibold text-txtmuted" data-i18n="vod_saved_hdr">Сохранённые стримеры и ссылки на VOD</h3>
          </div>
          <div id="streamersStrip" class="grid grid-cols-1 md:grid-cols-3 gap-4"></div>

          <div class="inset-box p-3.5 border-hairline flex flex-wrap items-center justify-between gap-2 text-[12px]">
            <div class="flex items-center gap-2">
              <span class="px-2 py-0.5 rounded-full bg-warning/15 text-warning font-semibold text-[11px]" data-i18n="demo_cands_badge">🟡 Демо-примеры нарезки</span>
              <span class="text-txtmuted" data-i18n="demo_cands_note">Ниже показан фиксированный пример разбора стрима (НЕ результат анализа вашей вставленной ссылки).</span>
            </div>
          </div>
          <div id="candidatesList" class="flex flex-col gap-4"></div>
        </div>
      </section>

      <!-- ==================== SCREEN 3: TEMPLATE & LAYOUT STUDIO ==================== -->
      <section id="scr-studio" class="screen-pane">
        <div class="flex flex-col sm:flex-row sm:items-end justify-between gap-3">
          <div>
            <h1 class="text-[28px] font-semibold tracking-tight" data-i18n="h1_studio">Студия макетов 9:16</h1>
            <p class="text-[13px] text-txtmuted mt-0.5" data-i18n="sub_studio">Настройте точное расположение элементов на холсте 1080×1920 — для кружков Telegram (работает сейчас) или для стримов 16:9</p>
          </div>
          <span id="studioSyncBadge" class="self-start px-3 py-1 rounded-full bg-success/15 border border-success/30 text-success text-[11px]" data-i18n="studio_sync_note">● Настройки Кружков сразу сохраняются в живой рендер</span>
        </div>

        <!-- Primary 2-Mode Separation + Saved Presets -->
        <div class="flex flex-col gap-3">
          <div class="flex flex-wrap items-center justify-between gap-3">
            <div class="inline-flex p-1 rounded-full bg-elevated border border-hairline text-[13px] font-medium">
              <button id="studioCatCircle" onclick="switchStudioCategory('circle')" class="px-4 py-1.5 rounded-full bg-accent text-white transition-all" data-i18n="st_cat_circle">⭕ Кружки Telegram (1:1 → 9:16)</button>
              <button id="studioCatStream" onclick="switchStudioCategory('stream')" class="px-4 py-1.5 rounded-full text-txtmuted hover:text-txtprimary transition-all" data-i18n="st_cat_stream">🎬 Стримы и видео (16:9 → 9:16)</button>
            </div>
            <div class="flex flex-wrap items-center gap-2">
              <button id="btnDeletePreset" onclick="deleteActivePreset()" class="hidden px-3 py-1.5 rounded-full border border-critical/30 text-critical hover:bg-critical/10 text-[12px]" data-i18n="btn_del_preset">Удалить</button>
              <button onclick="cloneActivePreset()" class="px-3.5 py-1.5 rounded-full bg-elevated border border-hairline hover:bg-hoverbg text-[12px] text-txtmuted hover:text-txtprimary" data-i18n="btn_clone_preset">📋 Клонировать</button>
              <button onclick="openNewPresetModal()" class="px-3 py-1.5 rounded-full bg-elevated border border-hairline hover:bg-hoverbg text-[12px] text-accent" data-i18n="btn_new_preset">+ Новый шаблон</button>
            </div>
          </div>
          <div id="presetTabs" class="flex flex-wrap items-center gap-2"></div>
        </div>

        <div class="grid grid-cols-1 lg:grid-cols-12 gap-6 items-start">
          <!-- Left Sticky iPhone 9:16 Live Preview (Exact 300x533 proportional scale of 1080x1920) -->
          <div class="lg:col-span-5 flex flex-col items-center gap-3.5 lg:sticky lg:top-20">
            <div class="w-[310px] rounded-[42px] border-[5px] border-zinc-800 bg-black p-[5px] relative shadow-2xl">
              <div class="w-24 h-4 bg-zinc-950 rounded-full mx-auto absolute top-2.5 left-1/2 -translate-x-1/2 z-40 border border-white/5 pointer-events-none"></div>
              <!-- Exact 9:16 stage: 300px wide x 533px tall (scale = 300 / 1080) -->
              <div id="phoneStage" class="w-[300px] h-[533px] relative overflow-hidden rounded-[34px] bg-black select-none">
                <img id="phoneBgImg" src="/api/preview/background/acc1/bg_beach.mp4" alt="" class="absolute inset-0 w-full h-full object-cover transition-all" onload="this.classList.remove('hidden')" onerror="this.classList.add('hidden')" />
                <div id="phoneBgLayer" class="hidden"></div>
                <div id="phoneCenterGuide" class="hidden absolute top-0 bottom-0 left-1/2 w-[1px] bg-warning/90 z-40 pointer-events-none"></div>

                <!-- STREAM MODE VIEWS (Hidden in Circle Mode) -->
                <div id="phoneGamingView" class="hidden relative z-10 w-full h-full flex flex-col">
                  <div id="phoneGamingCamSlot" style="height:40%;" class="relative overflow-hidden bg-zinc-950 border-b-2 border-accent/80 flex items-center justify-center">
                    <img id="phoneGamingCamImg" src="/api/v2/assets/sample-frame/sample_stream_16x9.jpg" alt="" class="absolute inset-0 w-full h-full object-cover object-left-top scale-150" />
                    <span class="relative z-10 px-2 py-0.5 rounded bg-black/75 text-[10px] text-white font-medium border border-accent/40" data-i18n="ph_cam_title">Зона веб-камеры (верх)</span>
                  </div>
                  <div class="flex-1 relative overflow-hidden bg-black flex items-center justify-center">
                    <img id="phoneGamingGameImg" src="/api/v2/assets/sample-frame/sample_stream_16x9.jpg" alt="" class="w-full h-full object-cover object-center" />
                    <span class="absolute bottom-2 left-2 px-2 py-0.5 rounded bg-black/75 text-[10px] text-white/90" data-i18n="ph_game_title">Игровая сцена 16:9</span>
                  </div>
                </div>

                <div id="phoneTalknetView" class="hidden relative z-10 w-full h-full overflow-hidden bg-black flex items-center justify-center">
                  <img id="phoneTalkImg" src="/api/v2/assets/sample-frame/sample_podcast_16x9.jpg" alt="" class="w-full h-full object-cover object-[28%_45%] transition-transform" />
                  <div class="absolute inset-6 border-2 border-dashed border-success/75 rounded-2xl pointer-events-none flex items-start justify-start p-2">
                    <span class="px-2 py-0.5 rounded bg-black/80 text-success text-[9px] font-mono" data-i18n="ph_focus_badge">АВТО-НАВЕДЕНИЕ 9:16</span>
                  </div>
                </div>

                <div id="phoneSlimeView" class="hidden relative z-10 w-full h-full flex flex-col">
                  <div class="h-[54%] relative overflow-hidden bg-black border-b-2 border-white/25 flex items-center justify-center">
                    <img id="phoneSlimeTopImg" src="/api/v2/assets/sample-frame/sample_stream_16x9.jpg" alt="" class="w-full h-full object-cover" />
                    <span class="absolute top-3 left-3 px-2 py-0.5 rounded bg-black/75 text-[10px] text-white" data-i18n="ph_slime_top">Основной клип 16:9</span>
                  </div>
                  <div class="h-[46%] relative overflow-hidden bg-black flex items-center justify-center">
                    <video id="phoneSlimeVideo" muted loop playsinline preload="none" class="w-full h-full object-cover"></video>
                    <span id="phoneBottomLabel" class="absolute bottom-2 left-2 right-2 text-center px-2 py-1 rounded bg-black/70 text-[10px] text-white/90" data-i18n="ph_slime_bot">🍭 Залипалка снизу</span>
                  </div>
                </div>

                <!-- CIRCLE MODE ELEMENTS (Draggable 1:1 Circle & Real Alpha Banner) -->
                <div id="phoneCirclePreview" class="hidden absolute inset-0 z-10">
                  <div id="phoneCircleShadow" class="absolute pointer-events-none"></div>
                  <div id="phoneCircleWin" title="Потяните, чтобы сдвинуть кружок" class="touch-none absolute overflow-hidden bg-black cursor-grab active:cursor-grabbing z-10">
                    <video id="phoneCircleVideo" poster="/api/preview/circle-frame" muted loop playsinline preload="none" class="w-full h-full object-cover pointer-events-none transition-transform"></video>
                  </div>
                  <div id="phoneBannerWrap" title="Потяните, чтобы сдвинуть баннер" class="touch-none absolute cursor-grab active:cursor-grabbing z-20 flex items-center justify-center">
                    <img id="phoneBannerImg" src="/api/preview/banner-frame?timestamp=2.0" alt="Banner" class="w-full h-auto pointer-events-none select-none" />
                  </div>
                </div>

                <!-- Shared Hook & Subtitles Overlay -->
                <div id="phoneHookBadge" class="hidden absolute top-10 left-4 right-4 z-30 text-center pointer-events-none">
                  <span class="inline-block px-3 py-1 rounded-xl bg-black/80 border border-white/15 text-white text-[12px] font-bold tracking-tight shadow-lg" data-i18n="ph_hook_sample">ДОСМОТРИ ДО КОНЦА 😱</span>
                </div>
                <div id="phoneCaptions" class="hidden absolute bottom-20 left-4 right-10 z-30 text-center pointer-events-none">
                  <span id="phoneCapSpan" class="text-[16px] font-extrabold text-white drop-shadow-[0_2px_6px_rgba(0,0,0,0.9)]">ВОТ ЭТО <span id="phoneCapHi" style="color:#FF9F0A;">МОМЕНТ</span></span>
                </div>
                <div id="phoneSafeZones" class="absolute inset-0 z-30 pointer-events-none">
                  <div class="absolute inset-2.5 border border-dashed border-success/45 rounded-2xl"></div>
                  <div class="absolute right-2.5 bottom-20 flex flex-col items-center gap-2.5 text-white/85 text-[10px]">
                    <span>❤️ 42K</span><span>💬 1.2K</span><span>↗️</span>
                  </div>
                  <div class="absolute bottom-3.5 left-3.5 right-12 text-[11px] text-white/80 truncate" data-i18n="ph_handle_cap">@reelsfactory_pro • Новый клип</div>
                </div>
              </div>
            </div>

            <!-- 16:9 Source Diagram (Visible ONLY in Stream Mode to visually show how 16:9 becomes 9:16!) -->
            <div id="streamSourceDiagram" class="hidden w-[310px] bento-card p-3 flex flex-col gap-2">
              <div class="text-[11px] font-medium text-txtmuted" data-i18n="st_16x9_diag">Исходник 16:9 → как вырезается в 9:16:</div>
              <div class="relative aspect-video rounded-xl overflow-hidden border border-hairline bg-black">
                <img id="streamDiagramImg" src="/api/v2/assets/sample-frame/sample_stream_16x9.jpg" alt="16:9 source" class="w-full h-full object-cover opacity-85" />
                <div id="diagCamBox" class="absolute top-1.5 left-1.5 w-[26%] h-[34%] border-2 border-accent bg-accent/15 rounded-md flex items-end p-1"><span id="diagCamLbl" class="text-[9px] bg-black/80 px-1 rounded text-accent" data-i18n="diag_cam">1. Вебка</span></div>
                <div id="diagGameBox" class="absolute inset-y-1 left-[28%] right-[28%] border-2 border-success bg-success/10 rounded-md flex items-end justify-center p-1"><span id="diagGameLbl" class="text-[9px] bg-black/80 px-1 rounded text-success" data-i18n="diag_game">2. Центр 9:16</span></div>
              </div>
            </div>

            <div id="phoneModeExplain" class="w-full max-w-[310px] inset-box p-3 text-[11px] text-txtmuted text-center leading-snug">—</div>

            <div class="flex flex-wrap items-center justify-center gap-2 max-w-[310px]">
              <button onclick="toggleSafeZones()" id="btnSafeZones" class="px-3 py-1.5 rounded-full bg-success/10 border border-success/30 text-success text-[11px] font-medium"></button>
              <label class="studio-circle-only cursor-pointer px-3 py-1.5 rounded-full bg-elevated border border-hairline hover:bg-hoverbg text-[11px] font-medium">
                <span data-i18n="btn_upload_test_circle">⭕ Тест-кружок</span>
                <input id="studioTestCircleInput" type="file" accept=".mp4,.mov" class="hidden" onchange="uploadTestCirclePreview(this)" />
              </label>
              <button onclick="resetTestCirclePreview()" class="studio-circle-only px-2.5 py-1.5 rounded-full bg-elevated border border-hairline hover:bg-hoverbg text-[11px]" title="Сбросить тест-кружок">↩️</button>
              <div class="studio-circle-only flex items-center gap-1.5 w-full justify-center mt-1">
                <select id="studioTestRenderAcc" onchange="loadStudio()" class="bg-elevated border border-hairline rounded-full px-2.5 py-1 text-[11px]"></select>
                <button onclick="runRealTestRender()" id="btnRealTestRender" class="px-3.5 py-1.5 rounded-full bg-accent text-white hover:bg-blue-500 text-[11px] font-medium" data-i18n="btn_test_render_15s">▶ Реальный тест-рендер (15с)</button>
              </div>
            </div>
          </div>

          <!-- Right Settings Panel (Strictly Filtered by Mode!) -->
          <div class="lg:col-span-7 flex flex-col gap-4">
            <div class="bento-card p-4 flex flex-wrap items-center justify-between gap-3">
              <div class="text-[12px] text-txtmuted" data-i18n="st_preset_name_lbl">Название шаблона:</div>
              <input id="inpPresetName" type="text" data-i18n-ph="st_preset_ph" class="inset-box px-3.5 py-1.5 text-[13px] w-56 focus:border-accent focus:ring-0" placeholder="Название шаблона" />
            </div>

            <!-- ===== STREAM MODE ONLY CARDS ===== -->
            <div class="studio-stream-only hidden flex flex-col gap-4">
              <div class="bento-card p-5 flex flex-col gap-4">
                <div class="flex items-center justify-between gap-2">
                  <h3 class="text-[15px] font-semibold" data-i18n="st_stream_card1">📐 1. Компоновка горизонтального видео 16:9</h3>
                  <span class="px-2.5 py-0.5 rounded-full bg-warning/15 text-warning text-[10px]" data-i18n="st_phase1_badge">🟡 Для сервера нарезки</span>
                </div>
                <div class="grid grid-cols-1 sm:grid-cols-3 gap-3" id="layoutTiles">
                  <button onclick="setLayoutMode('gaming_split')" data-lmode="gaming_split" class="lmode-tile inset-box p-3.5 text-left transition-all flex flex-col justify-between gap-1.5">
                    <div>
                      <div class="text-[13px] font-semibold" data-i18n="lm_gaming_t">🎮 Игровой сплит</div>
                      <p class="text-[11px] text-txtmuted mt-1 leading-snug" data-i18n="lm_gaming_d">Сверху вебка 16:9, снизу основной экран игры.</p>
                    </div>
                    <span class="self-start px-2 py-0.5 rounded-full bg-success/15 text-success text-[10px]" data-i18n="badge_monet_safe">✓ Монетизация OK</span>
                  </button>
                  <button onclick="setLayoutMode('talknet_crop')" data-lmode="talknet_crop" class="lmode-tile inset-box p-3.5 text-left transition-all flex flex-col justify-between gap-1.5">
                    <div>
                      <div class="text-[13px] font-semibold" data-i18n="lm_talk_t">🗣️ Авто-фокус</div>
                      <p class="text-[11px] text-txtmuted mt-1 leading-snug" data-i18n="lm_talk_d">ИИ сам наводит камеру 9:16 на говорящего (подкаст/IRL).</p>
                    </div>
                    <span class="self-start px-2 py-0.5 rounded-full bg-success/15 text-success text-[10px]" data-i18n="badge_monet_safe">✓ Монетизация OK</span>
                  </button>
                  <button onclick="setLayoutMode('slime_split')" data-lmode="slime_split" class="lmode-tile inset-box p-3.5 text-left transition-all flex flex-col justify-between gap-1.5">
                    <div>
                      <div class="text-[13px] font-semibold" data-i18n="lm_slime_t">🍭 Сплит + Залипалка</div>
                      <p class="text-[11px] text-txtmuted mt-1 leading-snug" data-i18n="lm_slime_d">Сверху видео 16:9, снизу гипно-клип из Ассетов.</p>
                    </div>
                    <span class="self-start px-2 py-0.5 rounded-full bg-warning/15 text-warning text-[10px]" data-i18n="badge_reach_risk">⚠️ Охваты (риск)</span>
                  </button>
                </div>

                <div id="streamCamHeightRow" class="inset-box p-3.5 flex flex-col gap-1.5 text-[12px]">
                  <div class="flex justify-between"><span class="text-txtmuted" data-i18n="st_cam_ratio">Высота окна веб-камеры сверху (%)</span><span id="valCamRatio" class="tabular-nums font-medium">40%</span></div>
                  <input id="inpCamRatio" type="range" min="25" max="50" step="1" value="40" oninput="syncStudioPreview()" />
                </div>

                <div id="streamSlimePickRow" class="hidden inset-box p-3.5 flex flex-col gap-1.5 text-[12px]">
                  <span class="text-txtmuted" data-i18n="st_slime_pick">Видео-залипалка для нижней половины 9:16</span>
                  <select id="inpSlimeAsset" onchange="syncStudioPreview()" class="bg-elevated border border-hairline rounded-lg px-2.5 py-1.5 text-[12px]"></select>
                </div>
              </div>

              <div class="bento-card p-5 flex flex-col gap-4">
                <h3 class="text-[15px] font-semibold" data-i18n="st_card3">💬 2. Субтитры и заголовок-хук 0–3с</h3>
                <div class="grid grid-cols-1 sm:grid-cols-3 gap-2.5 inset-box p-3.5 text-[12px]">
                  <label class="flex items-center gap-2 cursor-pointer">
                    <input id="inpSubsOn" type="checkbox" checked onchange="syncStudioPreview()" class="rounded bg-elevated border-hairline text-accent focus:ring-0" />
                    <span data-i18n="st_subs_dyn">Субтитры по словам</span>
                  </label>
                  <label class="flex items-center justify-between gap-2">
                    <span class="text-txtmuted" data-i18n="st_font">Шрифт:</span>
                    <select id="inpSubFont" onchange="syncStudioPreview()" class="bg-elevated border border-hairline rounded-lg px-2 py-1 text-[11px]">
                      <option value="Inter Black">Inter Black</option>
                      <option value="Montserrat ExtraBold">Montserrat</option>
                      <option value="DejaVu Sans Bold">DejaVu Bold</option>
                    </select>
                  </label>
                  <div class="flex items-center justify-between gap-2">
                    <select id="inpSubWords" onchange="syncStudioPreview()" class="bg-elevated border border-hairline rounded-lg px-2 py-1 text-[11px]">
                      <option value="1-3">1–3 слова</option>
                      <option value="1">По 1 слову</option>
                      <option value="2-4">2–4 слова</option>
                    </select>
                    <input id="inpHiColor" type="color" value="#FF9F0A" onchange="syncStudioPreview()" class="w-7 h-7 rounded bg-transparent border-0 cursor-pointer shrink-0" />
                  </div>
                </div>
                <div class="flex flex-wrap items-center justify-between gap-3 inset-box p-3.5">
                  <label class="flex items-center gap-2.5 text-[13px] cursor-pointer">
                    <input id="inpHookOnStream" type="checkbox" onchange="syncHookPair(this)" class="rounded bg-elevated border-hairline text-accent focus:ring-0" />
                    <span data-i18n="st_hook_on">Интрига сверху (первые 0–3.2с)</span>
                  </label>
                  <select id="inpHookMode" class="bg-elevated border border-hairline rounded-full px-3 py-1 text-[12px]">
                    <option value="ai_auto">Авто через ИИ</option>
                    <option value="list">Случайный из банка фраз</option>
                    <option value="manual">Вручную в карточке</option>
                    <option value="off">Отключен</option>
                  </select>
                </div>
              </div>
            </div>

            <!-- ===== CIRCLE MODE ONLY CARDS (Full Parity with Legacy Visual Studio /) ===== -->
            <div class="studio-circle-only flex flex-col gap-4">
              <!-- Card 1: Top Banner (Upload, Slide Preview, Position, Scale) -->
              <div class="bento-card p-5 flex flex-col gap-4">
                <div class="flex flex-wrap items-center justify-between gap-2">
                  <h3 class="text-[15px] font-semibold" data-i18n="st_ban_card">📢 1. Верхний баннер (прозрачный или видео)</h3>
                  <span id="activeBannerBadge" class="text-[11px] text-txtmuted font-mono">—</span>
                </div>
                <div class="inset-box p-3.5 flex flex-wrap items-center justify-between gap-2.5 text-[12px]">
                  <div class="flex flex-wrap items-center gap-2">
                    <label class="cursor-pointer px-3.5 py-1.5 rounded-full bg-accent text-white hover:bg-blue-500 font-medium">
                      <span data-i18n="btn_upload_banner">⬆️ Загрузить свой баннер</span>
                      <input id="inpBannerUpload" type="file" accept=".png,.webp,.jpg,.jpeg,.mp4,.mov" class="hidden" onchange="uploadCustomBanner(this)" />
                    </label>
                    <button onclick="resetCustomBanner()" class="px-3 py-1.5 rounded-full bg-elevated border border-hairline hover:bg-hoverbg text-txtmuted" data-i18n="btn_reset_banner">↩️ Стандартный</button>
                  </div>
                  <div class="inline-flex bg-elevated p-0.5 rounded-full border border-hairline text-[11px]">
                    <button onclick="setBannerPreviewSlide(2.0, this)" class="ban-slide-btn px-2.5 py-0.5 rounded-full bg-hoverbg text-txtprimary">2с</button>
                    <button onclick="setBannerPreviewSlide(28.0, this)" class="ban-slide-btn px-2.5 py-0.5 rounded-full text-txtmuted">28с</button>
                    <button onclick="setBannerPreviewSlide(55.0, this)" class="ban-slide-btn px-2.5 py-0.5 rounded-full text-txtmuted">55с</button>
                  </div>
                </div>
                <div class="grid grid-cols-1 sm:grid-cols-3 gap-3 text-[12px]">
                  <label class="inset-box p-3 flex flex-col gap-1">
                    <div class="flex justify-between"><span class="text-txtmuted" data-i18n="st_ban_y">Высота Y</span><span id="valBannerY" class="tabular-nums font-medium">0px</span></div>
                    <input id="inpBannerY" type="range" min="0" max="400" step="5" value="0" oninput="syncStudioPreview()" />
                  </label>
                  <label class="inset-box p-3 flex flex-col gap-1">
                    <div class="flex justify-between"><span class="text-txtmuted" data-i18n="st_banner_scale">Масштаб</span><span id="valBannerScale" class="tabular-nums font-medium">1.00x</span></div>
                    <input id="inpBannerScale" type="range" min="0.6" max="1.2" step="0.02" value="1.0" oninput="syncStudioPreview()" />
                  </label>
                  <label class="inset-box p-3 flex flex-col gap-1">
                    <div class="flex justify-between"><span class="text-txtmuted" data-i18n="st_x_off">Сдвиг X</span><button type="button" onclick="resetCenterAxis('banner')" class="text-accent hover:underline text-[10px]">🎯 0</button></div>
                    <input id="inpBannerX" type="range" min="-250" max="250" step="2" value="0" oninput="syncStudioPreview()" />
                    <span id="valBannerX" class="text-[10px] text-txtmuted tabular-nums">0px</span>
                  </label>
                </div>
              </div>

              <!-- Card 2: Circle Size, Y/X, Shape, Border, Shadow, Mirror -->
              <div class="bento-card p-5 flex flex-col gap-4">
                <h3 class="text-[15px] font-semibold" data-i18n="st_circ_card">⭕ 2. Кружок с видео (перетягивайте прямо в телефоне)</h3>
                <div class="grid grid-cols-1 sm:grid-cols-3 gap-3 text-[12px]">
                  <label class="inset-box p-3 flex flex-col gap-1">
                    <div class="flex justify-between"><span class="text-txtmuted" data-i18n="st_circ_size">Размер</span><span id="valCircleSize" class="tabular-nums font-medium">950px</span></div>
                    <input id="inpCircleSize" type="range" min="400" max="1080" step="10" value="950" oninput="syncStudioPreview()" />
                  </label>
                  <label class="inset-box p-3 flex flex-col gap-1">
                    <div class="flex justify-between"><span class="text-txtmuted" data-i18n="st_circ_y">Позиция Y</span><span id="valCircleY" class="tabular-nums font-medium">730px</span></div>
                    <input id="inpCircleY" type="range" min="400" max="1000" step="5" value="730" oninput="syncStudioPreview()" />
                  </label>
                  <label class="inset-box p-3 flex flex-col gap-1">
                    <div class="flex justify-between"><span class="text-txtmuted" data-i18n="st_x_off">Сдвиг X</span><button type="button" onclick="resetCenterAxis('circle')" class="text-accent hover:underline text-[10px]">🎯 0</button></div>
                    <input id="inpCircleX" type="range" min="-250" max="250" step="2" value="0" oninput="syncStudioPreview()" />
                    <span id="valCircleX" class="text-[10px] text-txtmuted tabular-nums">0px</span>
                  </label>
                </div>
                <div class="grid grid-cols-1 sm:grid-cols-2 gap-3 text-[12px]">
                  <div class="flex items-center justify-between inset-box px-3.5 py-2.5">
                    <span class="text-txtmuted" data-i18n="st_win_shape">Форма окна</span>
                    <div class="inline-flex bg-elevated p-0.5 rounded-full border border-hairline">
                      <button onclick="setWindowShape('circle')" id="shpCircle" class="px-2.5 py-0.5 rounded-full" data-i18n="shp_circle">Круг</button>
                      <button onclick="setWindowShape('rounded_square')" id="shpSquare" class="px-2.5 py-0.5 rounded-full" data-i18n="shp_square">Квадрат</button>
                    </div>
                  </div>
                  <label id="cornerRadiusBox" class="hidden inset-box px-3.5 py-2 flex flex-col gap-1">
                    <div class="flex justify-between"><span class="text-txtmuted" data-i18n="st_corner_rad">Скругление углов</span><span id="valCornerRad" class="tabular-nums">120px</span></div>
                    <input id="inpCornerRadius" type="range" min="20" max="240" step="5" value="120" oninput="syncStudioPreview()" />
                  </label>
                  <label class="inset-box px-3.5 py-2 flex flex-col gap-1">
                    <div class="flex justify-between"><span class="text-txtmuted" data-i18n="st_border_px">Белая рамка</span><span id="valBorderPx" class="tabular-nums">0px</span></div>
                    <input id="inpBorderPx" type="range" min="0" max="10" step="1" value="0" oninput="syncStudioPreview()" />
                  </label>
                  <div class="flex flex-wrap items-center justify-between gap-2 inset-box px-3.5 py-2">
                    <label class="flex items-center gap-2 cursor-pointer">
                      <input id="inpShadow" type="checkbox" checked onchange="syncStudioPreview()" class="rounded border-hairline bg-elevated text-accent focus:ring-0" />
                      <span data-i18n="st_shadow">Тень</span>
                    </label>
                    <label class="flex items-center gap-2 cursor-pointer">
                      <input id="inpMirror" type="checkbox" onchange="syncStudioPreview()" class="rounded border-hairline bg-elevated text-accent focus:ring-0" />
                      <span data-i18n="st_mirror">Отзеркалить</span>
                    </label>
                  </div>
                </div>
              </div>

              <!-- Card 3: 9:16 Background & Music -->
              <div class="bento-card p-5 flex flex-col gap-4">
                <h3 class="text-[15px] font-semibold" data-i18n="st_bg_mus_card">🎬 3. Фон 9:16, музыка и заголовок 0–3с</h3>
                <div class="grid grid-cols-1 sm:grid-cols-2 gap-3 text-[12px]">
                  <label class="inset-box p-3 flex flex-col gap-1.5">
                    <span class="text-txtmuted" data-i18n="st_bg_pick">Фон 9:16 (для Кружков)</span>
                    <select id="inpBgAsset" onchange="syncStudioPreview()" class="bg-elevated border border-hairline rounded-lg px-2.5 py-1.5 text-[12px]"></select>
                  </label>
                  <label class="inset-box p-3 flex flex-col gap-1.5">
                    <span class="text-txtmuted" data-i18n="st_mus_pick">Музыкальный трек</span>
                    <select id="inpMusicAsset" class="bg-elevated border border-hairline rounded-lg px-2.5 py-1.5 text-[12px]"></select>
                  </label>
                  <label class="inset-box p-3 flex flex-col gap-1">
                    <div class="flex justify-between"><span class="text-txtmuted" data-i18n="st_bg_dim">Затемнение фона</span><span id="valBgDim" class="tabular-nums">0.15</span></div>
                    <input id="inpBgDim" type="range" min="0" max="0.8" step="0.05" value="0.15" oninput="syncStudioPreview()" />
                  </label>
                  <label class="inset-box p-3 flex flex-col gap-1">
                    <div class="flex justify-between"><span class="text-txtmuted" data-i18n="st_bg_blur">Размытие фона</span><span id="valBgBlur" class="tabular-nums">1px</span></div>
                    <input id="inpBgBlur" type="range" min="0" max="10" step="1" value="1" oninput="syncStudioPreview()" />
                  </label>
                  <label class="inset-box p-3 flex flex-col gap-1">
                    <span class="text-txtmuted" data-i18n="st_music_mode">Режим музыки</span>
                    <select id="inpMusicMode" class="bg-elevated border border-hairline rounded-lg px-2.5 py-1.5 text-[12px]">
                      <option value="auto">Авто (добавлять на тихие видео)</option>
                      <option value="always">Всегда добавлять</option>
                      <option value="off">Без музыки</option>
                    </select>
                  </label>
                  <label class="inset-box p-3 flex flex-col gap-1">
                    <div class="flex justify-between"><span class="text-txtmuted" data-i18n="st_mus_vol">Громкость музыки</span><span id="valMusVol" class="tabular-nums">25%</span></div>
                    <input id="inpMusicVol" type="range" min="0" max="1" step="0.05" value="0.25" oninput="syncStudioPreview()" />
                  </label>
                  <label class="inset-box p-3 flex flex-col gap-1">
                    <span class="text-txtmuted" data-i18n="st_ducking">Приглушение при речи</span>
                    <select id="inpDucking" class="bg-elevated border border-hairline rounded-lg px-2.5 py-1.5 text-[12px]">
                      <option value="x4">Среднее (стандарт)</option>
                      <option value="x2">Мягкое</option>
                      <option value="x8">Сильное</option>
                    </select>
                  </label>
                  <label class="inset-box p-3 flex flex-col gap-1">
                    <div class="flex justify-between"><span class="text-txtmuted" data-i18n="st_fade_s">Плавное затухание</span><span id="valFadeS" class="tabular-nums">0.4s</span></div>
                    <input id="inpEndFade" type="range" min="0" max="2" step="0.1" value="0.4" oninput="syncStudioPreview()" />
                  </label>
                </div>
                <label class="flex items-center gap-2.5 inset-box p-3 text-[12px] cursor-pointer">
                  <input id="inpHookOn" type="checkbox" onchange="syncHookPair(this)" class="rounded bg-elevated border-hairline text-accent focus:ring-0" />
                  <span data-i18n="st_hook_on">Интригующий текст сверху (первые 0–3.2с рендера)</span>
                </label>
              </div>
            </div>

            <!-- Shared Export & Quality Footer Card -->
            <details class="bento-card p-5">
              <summary class="cursor-pointer text-[15px] font-semibold select-none" data-i18n="st_card5">🛡️ Качество 1080p, метаданные и длительность</summary>
              <div class="flex flex-col gap-3 mt-4 text-[12px]">
                <label class="flex items-center justify-between inset-box p-3 cursor-pointer">
                  <span data-i18n="st_uniquify">Свежие метаданные (без следов бота) и микро-сдвиг кадра</span>
                  <input id="inpUniquify" type="checkbox" checked class="rounded bg-elevated border-hairline text-accent focus:ring-0" />
                </label>
                <label class="flex items-center justify-between inset-box p-3">
                  <span data-i18n="st_quality">Качество видео при сохранении</span>
                  <select id="inpCrf" class="bg-elevated border border-hairline rounded-lg px-2.5 py-1 text-[12px]">
                    <option value="22">Максимальное (рекомендуется)</option>
                    <option value="23">Сбалансированное</option>
                    <option value="24">Быстрый рендер</option>
                  </select>
                </label>
                <label class="studio-stream-only flex items-center justify-between inset-box p-3">
                  <span data-i18n="st_max_dur">Ограничение длины ролика (10–180с, для Shorts ≤ 59.4с)</span>
                  <input id="inpMaxDur" type="number" min="10" max="180" step="0.1" value="59.4" class="w-20 bg-elevated border border-hairline rounded-lg px-2 py-1 text-right tabular-nums" />
                </label>
              </div>
            </details>

            <div class="bento-card p-4 flex flex-wrap items-center justify-between gap-3 border-accent/25">
              <span class="text-[12px] text-txtmuted"><span data-i18n="st_editing">Редактируется:</span> <strong id="activePresetName" class="text-txtprimary">—</strong></span>
              <button onclick="saveActivePreset()" class="px-5 py-2 rounded-full bg-accent hover:bg-blue-500 text-white text-[13px] font-medium" data-i18n="btn_save_changes">Сохранить изменения</button>
            </div>
          </div>
        </div>
      </section>

      <!-- ==================== SCREEN 4: QUEUE, CALENDAR & MANUAL DELIVERY ==================== -->
      <section id="scr-queue" class="screen-pane">
        <div class="flex flex-col sm:flex-row sm:items-end justify-between gap-3">
          <div>
            <h1 class="text-[28px] font-semibold tracking-tight" data-i18n="h1_queue">Очередь и календарь постов</h1>
            <p class="text-[13px] text-txtmuted mt-0.5" data-i18n="sub_queue">Все ваши ролики в одном месте: на проверке, в расписании автопоста и готовые к выкладке в Телеграм</p>
          </div>
        </div>

        <div class="flex flex-wrap items-center justify-between gap-3">
          <div class="flex flex-wrap items-center gap-2" id="qPlatformFilters">
            <button onclick="setQueuePlatform('all')" data-qp="all" class="qp-btn px-3.5 py-1.5 rounded-full text-[12px] font-medium bg-white text-black">Все (0)</button>
            <button onclick="setQueuePlatform('instagram')" data-qp="instagram" class="qp-btn px-3.5 py-1.5 rounded-full text-[12px] font-medium bg-elevated border border-hairline text-txtmuted">Instagram (0)</button>
            <button onclick="setQueuePlatform('youtube')" data-qp="youtube" class="qp-btn px-3.5 py-1.5 rounded-full text-[12px] font-medium bg-elevated border border-hairline text-txtmuted">YouTube (0)</button>
            <button onclick="setQueuePlatform('vk')" data-qp="vk" class="qp-btn px-3.5 py-1.5 rounded-full text-[12px] font-medium bg-elevated border border-hairline text-txtmuted">VK (0)</button>
            <button onclick="setQueuePlatform('tiktok')" data-qp="tiktok" class="qp-btn px-3.5 py-1.5 rounded-full text-[12px] font-medium bg-elevated border border-hairline text-txtmuted">TikTok (0)</button>
            <button onclick="setQueuePlatform('manual_tg')" data-qp="manual_tg" class="qp-btn px-3.5 py-1.5 rounded-full text-[12px] font-medium bg-elevated border border-hairline text-txtmuted">Ручной TG (0)</button>
          </div>

          <div class="flex flex-wrap items-center gap-2.5">
            <select id="qAccountFilter" onchange="onQueueAccountChange()" class="bg-elevated border border-hairline rounded-full px-3.5 py-1.5 text-[12px]">
              <option value="all">Все аккаунты</option>
            </select>
            <div class="inline-flex p-0.5 rounded-full bg-elevated border border-hairline text-[12px]">
              <button onclick="setQueueView('list')" id="qvList" class="px-3 py-1 rounded-full bg-hoverbg text-txtprimary" data-i18n="view_list">Список</button>
              <button onclick="setQueueView('calendar')" id="qvCal" class="px-3 py-1 rounded-full text-txtmuted" data-i18n="view_cal">Календарь</button>
            </div>
            <button onclick="openPurgeModal()" class="px-3.5 py-1.5 rounded-full border border-critical/40 text-critical hover:bg-critical/10 text-[12px] font-medium" data-i18n="btn_purge">Очистить очередь...</button>
          </div>
        </div>

        <div class="flex items-center justify-between gap-4 border-b border-hairline" id="queueTabsRow">
          <div class="flex items-center gap-5 overflow-x-auto text-[13px] font-medium">
            <button onclick="setQueueTab('needs_review')" data-qt="needs_review" class="qt-btn py-2.5 whitespace-nowrap border-b-2 border-transparent text-txtmuted"><span data-i18n="qt_review">На проверке</span> (<span id="qc_needs_review">0</span>)</button>
            <button onclick="setQueueTab('scheduled')" data-qt="scheduled" class="qt-btn py-2.5 whitespace-nowrap border-b-2 border-transparent text-txtmuted"><span data-i18n="qt_sched">В работе и графике</span> (<span id="qc_scheduled">0</span>)</button>
            <button onclick="setQueueTab('manual_ready')" data-qt="manual_ready" class="qt-btn py-2.5 whitespace-nowrap border-b-2 border-accent text-txtprimary"><span data-i18n="qt_manual">📱 Готово для ТГ</span> (<span id="qc_manual_ready">0</span>)</button>
            <button onclick="setQueueTab('posted')" data-qt="posted" class="qt-btn py-2.5 whitespace-nowrap border-b-2 border-transparent text-txtmuted"><span data-i18n="qt_posted">Опубликовано</span> (<span id="qc_posted">0</span>)</button>
            <button onclick="setQueueTab('failed')" data-qt="failed" class="qt-btn py-2.5 whitespace-nowrap border-b-2 border-transparent text-txtmuted"><span data-i18n="qt_failed">Ошибки</span> (<span id="qc_failed">0</span>)</button>
          </div>
          <button id="bulkApproveBtn" onclick="bulkApproveVisible()" class="hidden shrink-0 px-3.5 py-1 mb-1 rounded-full bg-accent text-white text-[12px] font-medium" data-i18n="btn_bulk_approve">✓ Одобрить все</button>
        </div>

        <div id="queueListContainer" class="flex flex-col gap-3.5"></div>
        <div id="queueCalendarWrap" class="hidden flex flex-col gap-4">
          <div id="calHeaderBar" class="inset-box p-3.5 flex flex-wrap items-center justify-between gap-3 text-[12px]">
            <span class="font-medium text-txtprimary" data-i18n="cal_hdr">📅 Недельный календарь публикаций (все площадки и статусы)</span>
            <span id="calStatsPill" class="text-txtmuted tabular-nums">—</span>
          </div>
          <div id="calUnscheduledStrip" class="hidden bento-card p-4 flex flex-col gap-2.5"></div>
          <div id="queueCalendarContainer" class="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-4 xl:grid-cols-7 gap-3"></div>
        </div>
      </section>

      <!-- ==================== SCREEN 5: ACCOUNTS & DELIVERY ==================== -->
      <section id="scr-accounts" class="screen-pane">
        <div class="flex flex-col sm:flex-row sm:items-end justify-between gap-3">
          <div>
            <h1 class="text-[28px] font-semibold tracking-tight"><span data-i18n="h1_accounts">Аккаунты и доставка</span> <span id="accountsCountBadge" class="text-txtmuted font-normal">(0)</span></h1>
            <p class="text-[13px] text-txtmuted mt-0.5" data-i18n="sub_accounts">Куда публикуются готовые ролики и какой способ используется (API, Trial Reels или Ручной ТГ через бота)</p>
          </div>
          <button onclick="openAddAccountModal()" class="px-4 py-2 rounded-full bg-accent hover:bg-blue-500 text-white text-[13px] font-medium self-start whitespace-nowrap" data-i18n="btn_add_acc">+ Подключить аккаунт</button>
        </div>
        <div class="inset-box p-3.5 text-[12px] text-txtmuted flex items-start gap-2.5">
          <span class="material-symbols-outlined text-accent shrink-0" style="font-size:18px;">hub</span>
          <span data-i18n="acc_multi_tip">Как работает мульти-постинг: один источник (ТГ-канал или стрим) можно привязать сразу к нескольким аккаунтам (Instagram + YouTube + VK). Для каждого профиля отдельно настраивается дневной лимит, шаблон из Студии и способ доставки.</span>
        </div>
        <div id="accountsGrid" class="grid grid-cols-1 lg:grid-cols-2 gap-5"></div>
      </section>

      <!-- ==================== SCREEN 6: ASSET LIBRARY ==================== -->
      <section id="scr-assets" class="screen-pane">
        <div>
          <h1 class="text-[28px] font-semibold tracking-tight" data-i18n="h1_assets">Ассеты и залипалки</h1>
          <p class="text-[13px] text-txtmuted mt-0.5" data-i18n="sub_assets">Реальная библиотека фонов 9:16, сплит-клипов («залипалок»), фоновой музыки и обложек Instagram</p>
        </div>

        <div class="flex flex-wrap items-center justify-between gap-3">
          <div class="flex flex-wrap items-center gap-2">
            <button onclick="setAssetTab('satisfying')" data-at="satisfying" class="at-btn px-3.5 py-1.5 rounded-full text-[13px] font-medium bg-accent/15 text-accent border border-accent/30">🍭 Залипалки (0)</button>
            <button onclick="setAssetTab('backgrounds')" data-at="backgrounds" class="at-btn px-3.5 py-1.5 rounded-full text-[13px] font-medium text-txtmuted hover:text-txtprimary">🎨 Фоны 9:16 (0)</button>
            <button onclick="setAssetTab('music')" data-at="music" class="at-btn px-3.5 py-1.5 rounded-full text-[13px] font-medium text-txtmuted hover:text-txtprimary">🎵 Музыка (0)</button>
            <button onclick="setAssetTab('covers')" data-at="covers" class="at-btn px-3.5 py-1.5 rounded-full text-[13px] font-medium text-txtmuted hover:text-txtprimary">🏷️ Обложки IG (0)</button>
          </div>
          <div class="flex flex-wrap items-center gap-2">
            <select id="assetBgAccountSelect" onchange="loadAssets()" class="hidden bg-elevated border border-hairline rounded-full px-3 py-1.5 text-[12px]"></select>
            <select id="assetSatCatSelect" class="bg-elevated border border-hairline rounded-full px-3 py-1.5 text-[12px]">
              <option value="Мои клипы">Мои клипы</option>
              <option value="ASMR Soap">ASMR Soap</option>
              <option value="Parkour">Parkour</option>
              <option value="GTA Ramp">GTA Ramp</option>
            </select>
            <label class="cursor-pointer px-4 py-2 rounded-full bg-inset border border-hairline hover:bg-hoverbg text-[12px] font-medium">
              <span id="assetUploadLabel">+ Загрузить клип</span>
              <input id="assetUploadInput" type="file" accept=".mp4,.mov,.m4v" class="hidden" onchange="uploadAssetForTab(this)" />
            </label>
          </div>
        </div>

        <div id="assetSubFilterRow" class="flex flex-wrap items-center gap-2"></div>

        <div class="inset-box p-3.5 text-[12px] text-txtmuted flex items-center gap-2">
          <span class="material-symbols-outlined text-accent" style="font-size:18px;">info</span>
          <span data-i18n="asset_tip">Нажмите ▶ на любой карточке для просмотра видео. Общие системные клипы занимают 0 МБ вашей квоты, а пользовательские загрузки хранятся на постоянном диске.</span>
        </div>

        <div id="assetsGrid" class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4"></div>
      </section>

      <!-- ==================== SCREEN 7: SETTINGS & BILLING ==================== -->
      <section id="scr-settings" class="screen-pane">
        <div>
          <h1 class="text-[28px] font-semibold tracking-tight" data-i18n="h1_settings">Настройки, безопасность и биллинг</h1>
          <p class="text-[13px] text-txtmuted mt-0.5" data-i18n="sub_settings">Язык, часовой пояс, уведомления Telegram-бота, статус AI-модулей, лимиты и диагностика диска</p>
        </div>

        <div class="grid grid-cols-1 lg:grid-cols-2 gap-5">
          <div class="flex flex-col gap-5">
            <div class="bento-card p-5 flex flex-col gap-4">
              <div class="flex items-center justify-between">
                <h3 class="text-[15px] font-semibold" data-i18n="set_ws_title">Рабочее пространство и язык</h3>
                <span id="wsIdBadge" class="text-[11px] text-txtmuted font-mono">ws_94a2f</span>
              </div>
              <label class="flex flex-col gap-1 text-[12px]">
                <span class="text-txtmuted" data-i18n="set_ws_name">Название проекта</span>
                <input id="wsNameInput" type="text" class="inset-box px-3.5 py-2 text-[13px] focus:border-accent focus:ring-0" value="Reels Agency #1" />
              </label>
              <div class="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <label class="flex flex-col gap-1 text-[12px]">
                  <span class="text-txtmuted" data-i18n="set_ws_tz">Часовой пояс</span>
                  <select id="wsTzSelect" class="inset-box px-3 py-2 text-[13px] focus:border-accent focus:ring-0">
                    <option value="Europe/Moscow">Europe/Moscow (UTC+3)</option>
                    <option value="Europe/Kyiv">Europe/Kyiv (UTC+2)</option>
                    <option value="Asia/Almaty">Asia/Almaty (UTC+5)</option>
                    <option value="UTC">UTC</option>
                  </select>
                </label>
                <div class="flex flex-col gap-1 text-[12px]">
                  <span class="text-txtmuted" data-i18n="set_ws_lang">Язык интерфейса</span>
                  <div class="inset-box p-1 grid grid-cols-2 gap-1">
                    <button onclick="setLang('ru')" id="setLangRu" class="py-1.5 rounded-lg text-[12px] font-medium">Русский</button>
                    <button onclick="setLang('en')" id="setLangEn" class="py-1.5 rounded-lg text-[12px] font-medium">English</button>
                  </div>
                </div>
              </div>
              <button onclick="saveWorkspaceSettings()" class="self-start px-4 py-2 rounded-full bg-accent text-white text-[12px] font-medium" data-i18n="btn_save_settings">Сохранить настройки</button>
            </div>

            <div class="bento-card p-5 flex flex-col gap-3.5">
              <div class="flex items-center justify-between gap-2">
                <h3 class="text-[15px] font-semibold" data-i18n="set_tg_title">Telegram-бот помощник</h3>
                <span id="wsTgLinkedBadge" class="px-2.5 py-0.5 rounded-full bg-inset text-txtmuted text-[11px]">@yusup_admin</span>
              </div>
              <div class="flex flex-col gap-2 text-[12px]">
                <label class="flex items-center justify-between inset-box p-2.5 cursor-pointer">
                  <span data-i18n="set_tg_rev">Присылать ролики на проверку в Telegram</span>
                  <input id="wsTgReview" type="checkbox" onchange="saveWorkspaceSettings()" class="rounded bg-elevated border-hairline text-accent" checked />
                </label>
                <label class="flex items-center justify-between inset-box p-2.5 cursor-pointer">
                  <span data-i18n="set_tg_man">Выдавать MP4 для ручной выкладки</span>
                  <input id="wsTgManual" type="checkbox" onchange="saveWorkspaceSettings()" class="rounded bg-elevated border-hairline text-accent" checked />
                </label>
                <label class="flex items-center justify-between inset-box p-2.5 cursor-pointer">
                  <span data-i18n="set_tg_sum">Ежедневная сводка статистики</span>
                  <input id="wsTgSummary" type="checkbox" onchange="saveWorkspaceSettings()" class="rounded bg-elevated border-hairline text-accent" />
                </label>
              </div>
            </div>

            <div class="bento-card p-5 flex flex-col gap-3.5">
              <h3 class="text-[15px] font-semibold" data-i18n="set_ai_title">AI-движки и временное облако</h3>
              <div class="inset-box p-3 flex items-center justify-between text-[13px]">
                <div><div data-i18n="set_groq">Распознавание речи (Groq Whisper)</div><div class="text-[11px] text-txtmuted">Субтитры и транскрибация пиков</div></div>
                <span id="badgeGroq" class="px-2.5 py-0.5 rounded-full text-[11px]">—</span>
              </div>
              <div class="inset-box p-3 flex items-center justify-between text-[13px]">
                <div><div data-i18n="set_gemini">Оценка моментов (Gemini Flash-Lite)</div><div class="text-[11px] text-txtmuted">Заголовки-хуки и отбор хайлайтов</div></div>
                <span id="badgeGemini" class="px-2.5 py-0.5 rounded-full text-[11px]">—</span>
              </div>
              <div class="inset-box p-3 flex items-center justify-between text-[13px]">
                <div><div data-i18n="set_r2">Временный хостинг для Instagram API (R2)</div><div class="text-[11px] text-txtmuted">Загрузка ролика в момент публикации + очистка</div></div>
                <span id="badgeR2" class="px-2.5 py-0.5 rounded-full text-[11px]">—</span>
              </div>
            </div>
          </div>

          <div class="flex flex-col gap-5">
            <div class="bento-card p-5 flex flex-col gap-4">
              <div class="flex items-center justify-between">
                <h3 class="text-[15px] font-semibold" data-i18n="set_quotas_title">Лимиты и использование</h3>
                <span id="planTierBadge" class="px-2.5 py-0.5 rounded-full bg-inset border border-hairline text-[11px] text-txtmuted">Starter</span>
              </div>
              <div class="flex flex-col gap-3 text-[12px]">
                <div>
                  <div class="flex justify-between mb-1"><span class="text-txtmuted" data-i18n="q_acc_lbl">Подключённые аккаунты</span><span id="qAccVal" class="tabular-nums">0 / 5</span></div>
                  <div class="h-1.5 rounded-full bg-inset overflow-hidden"><div id="qAccBar" class="h-full bg-accent rounded-full" style="width:20%"></div></div>
                </div>
                <div>
                  <div class="flex justify-between mb-1"><span class="text-txtmuted" data-i18n="q_asr_lbl">Минуты распознавания речи</span><span id="qAsrVal" class="tabular-nums">0 / 120 мин</span></div>
                  <div class="h-1.5 rounded-full bg-inset overflow-hidden"><div id="qAsrBar" class="h-full bg-accent rounded-full" style="width:2%"></div></div>
                </div>
                <div>
                  <div class="flex justify-between mb-1"><span class="text-txtmuted" data-i18n="q_disk_lbl">Личные загруженные клипы</span><span id="qPersVal" class="tabular-nums">0 / 2048 МБ</span></div>
                  <div class="h-1.5 rounded-full bg-inset overflow-hidden"><div id="qPersBar" class="h-full bg-success rounded-full" style="width:2%"></div></div>
                </div>
              </div>
            </div>

            <div class="bento-card p-5 flex flex-col gap-3.5">
              <div class="flex items-center justify-between">
                <h3 class="text-[15px] font-semibold" data-i18n="set_storage_title">Диск сервера и системные логи</h3>
                <button onclick="cleanupServerCache()" class="px-3 py-1 rounded-full bg-inset border border-hairline hover:bg-hoverbg text-[11px]" data-i18n="btn_clean_cache">Очистить кэш</button>
              </div>
              <div class="w-full h-2 rounded-full bg-inset overflow-hidden flex" id="storageSegmentedBar"></div>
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
    <button data-mob-nav="overview" onclick="goScreen('overview')" class="mob-nav-item flex flex-col items-center gap-0.5 text-[10px] text-accent"><span class="material-symbols-outlined">dashboard</span><span data-i18n="mob_overview">Обзор</span></button>
    <button data-mob-nav="sources" onclick="goScreen('sources')" class="mob-nav-item flex flex-col items-center gap-0.5 text-[10px] text-txtmuted"><span class="material-symbols-outlined">content_cut</span><span data-i18n="mob_sources">Источники</span></button>
    <button data-mob-nav="studio" onclick="goScreen('studio')" class="mob-nav-item flex flex-col items-center gap-0.5 text-[10px] text-txtmuted"><span class="material-symbols-outlined">style</span><span data-i18n="mob_studio">Студия</span></button>
    <button data-mob-nav="queue" onclick="goScreen('queue')" class="mob-nav-item flex flex-col items-center gap-0.5 text-[10px] text-txtmuted"><span class="material-symbols-outlined">calendar_month</span><span data-i18n="mob_queue">Очередь</span></button>
    <button onclick="document.getElementById('mobileMoreDrawer').classList.toggle('hidden')" class="flex flex-col items-center gap-0.5 text-[10px] text-txtmuted"><span class="material-symbols-outlined">menu</span><span data-i18n="mob_more">Ещё</span></button>
  </nav>

  <div id="mobileMoreDrawer" class="hidden fixed inset-0 bg-black/70 z-50 flex items-end lg:hidden" onclick="if(event.target===this)this.classList.add('hidden')">
    <div class="w-full bg-elevated border-t border-hairline rounded-t-3xl p-5 flex flex-col gap-2">
      <button onclick="goScreen('accounts');document.getElementById('mobileMoreDrawer').classList.add('hidden')" class="inset-box p-3.5 text-left text-[14px]">🌐 <span data-i18n="nav_accounts">Аккаунты</span></button>
      <button onclick="goScreen('assets');document.getElementById('mobileMoreDrawer').classList.add('hidden')" class="inset-box p-3.5 text-left text-[14px]">📦 <span data-i18n="nav_assets">Ассеты и фоны</span></button>
      <button onclick="goScreen('settings');document.getElementById('mobileMoreDrawer').classList.add('hidden')" class="inset-box p-3.5 text-left text-[14px]">⚙️ <span data-i18n="nav_settings">Настройки</span></button>
    </div>
  </div>

  <!-- Modals -->
  <div id="importModal" class="hidden fixed inset-0 bg-black/75 z-50 flex items-center justify-center p-4" onclick="if(event.target===this)closeModal('importModal')">
    <div class="bento-card w-full max-w-lg p-6 flex flex-col gap-4">
      <div class="flex items-center justify-between"><h3 class="text-[17px] font-semibold" data-i18n="mod_imp_title">Добавить контент в работу</h3><button onclick="closeModal('importModal')" class="text-txtmuted hover:text-txtprimary">✕</button></div>
      <div class="flex gap-2 text-[12px]">
        <button onclick="switchImportTab('mp4')" id="impTabMp4" class="px-3 py-1.5 rounded-full bg-accent text-white" data-i18n="mod_imp_mp4">Загрузить свой MP4 (Работает)</button>
        <button onclick="switchImportTab('vod')" id="impTabVod" class="px-3 py-1.5 rounded-full bg-inset border border-hairline text-txtmuted" data-i18n="mod_imp_vod">Ссылка на VOD (Скоро)</button>
      </div>
      <div id="impPaneMp4" class="flex flex-col gap-3">
        <select id="modalMp4Account" class="inset-box px-3 py-2 text-[13px]"></select>
        <input id="modalMp4Caption" type="text" placeholder="Подпись к видео (необязательно)" class="inset-box px-3.5 py-2 text-[13px]" />
        <input id="modalMp4File" type="file" accept=".mp4,.mov,.m4v" class="text-[12px] text-txtmuted" />
        <button onclick="submitMp4Modal()" id="btnSubmitMp4" class="py-2.5 rounded-full bg-accent text-white text-[13px] font-medium" data-i18n="mod_imp_go">Загрузить и поставить в очередь</button>
      </div>
      <div id="impPaneVod" class="hidden flex-col gap-3">
        <input id="modalVodUrl" type="url" placeholder="https://twitch.tv/... или https://kick.com/..." class="inset-box px-3.5 py-2.5 text-[13px]" />
        <button onclick="submitVodModal()" class="py-2.5 rounded-full bg-accent text-white text-[13px] font-medium" data-i18n="mod_vod_go">Сохранить VOD-ссылку</button>
      </div>
    </div>
  </div>

  <div id="sourceModal" class="hidden fixed inset-0 bg-black/75 z-50 flex items-center justify-center p-4" onclick="if(event.target===this)closeModal('sourceModal')">
    <div class="bento-card w-full max-w-md p-6 flex flex-col gap-3">
      <div class="flex items-center justify-between"><h3 class="text-[17px] font-semibold" data-i18n="mod_src_title">Добавить источник контента</h3><button onclick="closeModal('sourceModal')" class="text-txtmuted hover:text-txtprimary">✕</button></div>
      <select id="srcModalType" onchange="syncSourceAutoToggle()" class="inset-box px-3 py-2 text-[13px]">
        <option value="tg_channel">⭕ Telegram-канал (Кружки — работает сейчас)</option>
        <option value="twitch">🎮 Twitch стример (Скоро)</option>
        <option value="kick">🎮 Kick стример (Скоро)</option>
        <option value="youtube">📺 YouTube канал / VOD (Скоро)</option>
      </select>
      <input id="srcModalHandle" type="text" placeholder="@канал или https://twitch.tv/streamer" class="inset-box px-3.5 py-2 text-[13px]" />
      <select id="srcModalDist" class="inset-box px-3 py-2 text-[13px]">
        <option value="crosspost">Кросспост во все выбранные аккаунты</option>
        <option value="round_robin">По очереди (Round-Robin)</option>
      </select>
      <div class="inset-box p-3 flex flex-col gap-1.5">
        <span class="text-[11px] text-txtmuted" data-i18n="mod_src_targets">Целевые аккаунты (опционально)</span>
        <div id="srcModalTargets" class="flex flex-wrap gap-2 text-[12px]"></div>
      </div>
      <div class="grid grid-cols-3 gap-2 text-[11px]">
        <label class="flex flex-col gap-1"><span class="text-txtmuted">Мин (с)</span><input id="srcModalMin" type="number" min="1" max="300" value="3" class="inset-box px-2 py-1 text-[12px]" /></label>
        <label class="flex flex-col gap-1"><span class="text-txtmuted">Макс (с)</span><input id="srcModalMax" type="number" min="5" max="600" value="85" class="inset-box px-2 py-1 text-[12px]" /></label>
        <label class="flex flex-col gap-1"><span class="text-txtmuted">Буфер</span><input id="srcModalBuf" type="number" min="1" max="200" value="25" class="inset-box px-2 py-1 text-[12px]" /></label>
      </div>
      <label class="flex items-center gap-2 text-[12px]"><input id="srcModalAuto" type="checkbox" checked class="rounded bg-inset border-hairline text-accent" /><span data-i18n="mod_src_auto">Авто-сбор каждые 15 мин</span></label>
      <button onclick="submitNewSource()" class="py-2.5 rounded-full bg-accent text-white text-[13px] font-medium" data-i18n="mod_src_save">Сохранить источник</button>
    </div>
  </div>

  <div id="accountModal" class="hidden fixed inset-0 bg-black/75 z-50 flex items-center justify-center p-4" onclick="if(event.target===this)closeModal('accountModal')">
    <div class="bento-card w-full max-w-md p-6 flex flex-col gap-3">
      <div class="flex items-center justify-between"><h3 class="text-[17px] font-semibold" data-i18n="mod_acc_title">Подключить аккаунт</h3><button onclick="closeModal('accountModal')" class="text-txtmuted hover:text-txtprimary">✕</button></div>
      <input id="accModalKey" type="text" placeholder="Ключ профиля (латиница: ig_main2)" class="inset-box px-3.5 py-2 text-[13px]" />
      <input id="accModalHandle" type="text" placeholder="@nickname (отображаемое имя)" class="inset-box px-3.5 py-2 text-[13px]" />
      <select id="accModalPlat" onchange="syncAccModalDeliveryOpts()" class="inset-box px-3 py-2 text-[13px]">
        <option value="instagram">Instagram</option>
        <option value="youtube">YouTube Shorts</option>
        <option value="vk">VK Видео / Клипы</option>
        <option value="tiktok">TikTok</option>
      </select>
      <select id="accModalDeliv" class="inset-box px-3 py-2 text-[13px]"></select>
      <button onclick="submitNewAccount()" class="py-2.5 rounded-full bg-accent text-white text-[13px] font-medium" data-i18n="mod_acc_save">Создать профиль</button>
    </div>
  </div>

  <div id="presetModal" class="hidden fixed inset-0 bg-black/75 z-50 flex items-center justify-center p-4" onclick="if(event.target===this)closeModal('presetModal')">
    <div class="bento-card w-full max-w-md p-6 flex flex-col gap-3">
      <div class="flex items-center justify-between"><h3 class="text-[17px] font-semibold" data-i18n="mod_pre_title">Новый шаблон Студии</h3><button onclick="closeModal('presetModal')" class="text-txtmuted hover:text-txtprimary">✕</button></div>
      <input id="preModalName" type="text" placeholder="Название (например: Игровой клип #2)" class="inset-box px-3.5 py-2 text-[13px]" />
      <button onclick="submitNewPreset()" class="py-2.5 rounded-full bg-accent text-white text-[13px] font-medium" data-i18n="mod_pre_create">Создать</button>
    </div>
  </div>

  <!-- Clone Queue Modal (Source -> Target) -->
  <div id="cloneModal" class="hidden fixed inset-0 bg-black/75 z-50 flex items-center justify-center p-4" onclick="if(event.target===this)closeModal('cloneModal')">
    <div class="bento-card w-full max-w-md p-6 flex flex-col gap-3">
      <div class="flex items-center justify-between"><h3 class="text-[17px] font-semibold" data-i18n="mod_clone_title">Клонировать очередь роликов</h3><button onclick="closeModal('cloneModal')" class="text-txtmuted hover:text-txtprimary">✕</button></div>
      <p class="text-[12px] text-txtmuted">Скопировать готовые к выкладке ролики ИЗ <strong id="cloneSourceLabel" class="text-txtprimary">—</strong> В аккаунт:</p>
      <select id="cloneTargetSelect" class="inset-box px-3 py-2 text-[13px]"></select>
      <button id="btnCloneSubmit" onclick="submitCloneQueue()" class="py-2.5 rounded-full bg-accent text-white text-[13px] font-medium" data-i18n="mod_clone_go">Скопировать очередь</button>
    </div>
  </div>

  <!-- Clean Dark Purge Confirmation Modal -->
  <div id="purgeModal" class="hidden fixed inset-0 bg-black/75 z-50 flex items-center justify-center p-4" onclick="if(event.target===this)closeModal('purgeModal')">
    <div class="bento-card w-full max-w-md p-6 flex flex-col gap-3.5">
      <div class="flex items-center justify-between"><h3 class="text-[17px] font-semibold text-critical">Очистка буфера очереди</h3><button onclick="closeModal('purgeModal')" class="text-txtmuted hover:text-txtprimary">✕</button></div>
      <p id="purgeModalDesc" class="text-[13px] text-txtmuted leading-relaxed">—</p>
      <div class="flex items-center justify-end gap-2 pt-2">
        <button onclick="closeModal('purgeModal')" class="px-4 py-2 rounded-full bg-inset border border-hairline text-[12px]">Отмена</button>
        <button onclick="confirmPurgeQueue()" class="px-4 py-2 rounded-full bg-critical text-white text-[12px] font-medium">Удалить ожидающие</button>
      </div>
    </div>
  </div>

  <!-- Media Preview Lightbox Modal (Video or Image) -->
  <div id="videoModal" class="hidden fixed inset-0 bg-black/85 z-50 flex items-center justify-center p-4" onclick="if(event.target===this)closeVideoModal()">
    <div class="bento-card w-full max-w-sm p-4 flex flex-col gap-3">
      <div class="flex items-center justify-between">
        <span id="videoModalTitle" class="text-[14px] font-semibold truncate">Предпросмотр</span>
        <button onclick="closeVideoModal()" class="text-txtmuted hover:text-txtprimary">✕</button>
      </div>
      <div class="aspect-[9/16] w-full rounded-2xl overflow-hidden bg-black border border-hairline flex items-center justify-center">
        <video id="videoModalPlayer" controls loop playsinline class="w-full h-full object-contain"></video>
        <img id="imageModalViewer" alt="" class="hidden w-full h-full object-contain" />
      </div>
    </div>
  </div>

  <div id="toastBox" class="hidden fixed bottom-20 lg:bottom-6 right-4 sm:right-6 left-4 sm:left-auto max-w-[calc(100vw-2rem)] sm:max-w-md z-50 px-4 py-2.5 rounded-2xl bg-elevated border border-accent/40 text-[13px] shadow-xl"></div>

<script>
function escapeHtml(v) {
  return String(v ?? '').replace(/[&<>"']/g, c => ({ '&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;' }[c]));
}

const STATE = {
  screen: 'overview',
  lang: 'ru',
  localeSeq: 0,
  autopilot: false,
  worker: { busy: false, active_clip_id: null, queued_count: 0 },
  sourceMode: 'tg',
  candFilter: 'all',
  presets: [],
  activePresetKey: 'tg_circles',
  previewSource: 'circle',
  bannerSlideTs: 2.0,
  studioCamRatio: 40,
  safeZones: true,
  dragBound: false,
  queueTab: '',
  queuePlatform: 'all',
  queueView: 'list',
  queueItems: [],
  selectedQueueIds: new Set(),
  assetTab: 'satisfying',
  satFilter: 'all',
  assetsCache: { satisfying: [], backgrounds: [], music: [], covers: [], target_account: 'acc1' },
  logFilter: 'ALL',
  logsCache: [],
  accountsCache: [],
  sourcesCache: [],
  cloneSourceKey: '',
  reqSeq: { overview: 0, sources: 0, studio: 0, queue: 0, accounts: 0, assets: 0, settings: 0 }
};

const I18N = {
  ru: {
    nav_overview: 'Обзор', nav_sources: 'Источники', nav_studio: 'Студия макетов',
    nav_queue: 'Очередь постов', nav_accounts: 'Аккаунты', nav_assets: 'Ассеты и фоны', nav_settings: 'Настройки',
    mob_overview: 'Обзор', mob_sources: 'Источники', mob_studio: 'Студия', mob_queue: 'Очередь', mob_more: 'Ещё',
    legacy_link: 'Классическая студия (/)', tg_bot_ok: 'Telegram-бот подключён', tg_bot_no: 'Бот не настроен', tg_bot_checking: 'Проверка бота...',
    btn_add_content: '+ Добавить контент', worker_ready: 'Воркер: готов', worker_busy: 'Рендерится клип',
    h1_overview: 'Обзор фермы', sub_overview: 'Состояние конвейера «источники → оформление 9:16 → очередь и публикация» на сегодня',
    btn_guide_toggle: 'Как это работает?', guide_badge: 'СХЕМА РАБОТЫ', guide_title: 'Как видео попадают от источников в соцсети за 4 шага', hide: 'Скрыть',
    badge_live_now: 'Работает',
    g_s1_t: '1. Источники видео', g_s1_d: 'ТГ-каналы с кружками и загрузка своих MP4 работают уже сейчас. Авто-нарезка стримов Twitch/Kick появится позже.',
    g_s2_t: '2. Студия макетов', g_s2_d: 'Оформление кружков на фоне 9:16 рендерится вживую, а режимы сплит/авто-фокус/залипалка можно протестировать в конструкторе.',
    g_s3_t: '3. Очередь и проверка', g_s3_d: 'Здесь лежат ВСЕ ролики: в работе, на проверке, в расписании и готовые для ручной выкладки через Телеграм.',
    g_s4_t: '4. Аккаунты и выкладка', g_s4_d: 'Подключите Instagram (API / Trial Reels), YouTube Shorts, VK или выберите Ручной ТГ без автоматических публикаций.',
    ph_quick_vod: 'Сохранить ссылку Twitch / Kick / YouTube (авто-нарезка скоро)...', notif_title: 'События и уведомления',
    btn_find_highlights: 'Сохранить VOD-ссылку', btn_scan_tg: '⚡ Собрать кружки ТГ', btn_upload_mp4: '⬆️ Загрузить свой MP4', btn_manage_tg: 'Мои ТГ-каналы →',
    kpi_highlights: 'Моменты со стримов', kpi_open_triage: 'Отбор моментов →', kpi_review: 'Готово на проверку', kpi_open_queue: 'Перейти в очередь →',
    kpi_scheduled: 'Запланировано сегодня', kpi_sources: 'Активные источники',
    sec_attention: 'Требует внимания', sec_timeline: 'График на сегодня',
    h1_sources: 'Источники видео и отбор моментов', sub_sources: 'Откуда система берёт исходники: Telegram-каналы с кружками (работает) или стримеры Twitch / Kick / YouTube (скоро)',
    btn_add_source: '+ Добавить источник', btn_collect_tg_short: '⚡ Собрать кружки', btn_mp4_short: '⬆️ Загрузить MP4',
    tab_streamers: '🎮 Стримеры и VOD (Скоро)', tab_tg_channels: '⭕ Telegram-каналы (Работает)',
    flt_all: 'Все', flt_unique: 'Без дублей', flt_quiet: '🤫 Тихие моменты',
    src_tg_live_badge: '🟢 Работает сейчас', src_tg_live_desc: 'Подключённые публичные @каналы автоматически синхронизируются со сборщиком. Нажмите «Запустить сбор» или включите Автопилот — новые кружки сразу попадут в рендер 9:16 и «Очередь постов».',
    btn_run_collect_now: '⚡ Запустить сбор',
    src_vod_demo_badge: '🟡 Демо-предпросмотр • Скоро', src_vod_demo_desc: 'Вы уже можете сохранять стримеров и ссылки на записи (VOD) и тестировать отбор хайлайтов. Ниже показано, как система разбирает 4-часовой стрим шаг за шагом; реальная загрузка с Twitch/Kick включится вместе с сервером авто-нарезки.',
    vod_pipe_title: '⚙️ Как обрабатывается ссылка на стрим / VOD', vod_route_lbl: 'Рассылка: Кросс-пост YouTube + IG + VK',
    vp_s1_t: '1. Сканирование VOD', vp_s1_d: 'Читаем длину записи (4ч+), FPS и положение веб-камеры 16:9.',
    vp_s2_t: '2. Пики + Тихие', vp_s2_d: 'Ищем взрыв чата ×2.5+. «Тихие моменты» ловят клатчи без крика.',
    vp_s3_t: '3. AI-оценка сцен', vp_s3_d: 'Расшифровка речи + отбор 8–15 сцен с завязкой 0–3с и финалом.',
    vp_s4_t: '4. Без дублей', vp_s4_d: 'Сверка с базой выложенных клипов; при совпадении сдвиг ±3с.',
    vp_s5_t: '5. Нарезка 9:16', vp_s5_d: 'Склейка по шаблону Студии → рассылка в YouTube / IG / VK.',
    vod_saved_hdr: 'Сохранённые стримеры и ссылки на VOD',
    demo_cands_badge: '🟡 Демо-примеры нарезки',
    demo_cands_note: 'Ниже показан фиксированный пример разбора стрима (НЕ результат анализа вашей вставленной ссылки).',
    tg_donors_title: 'Подключённые Telegram-каналы', tg_donors_sub: 'Автоматический сбор видеокружков с защитой от переполнения диска и повторов', btn_add_tg: '+ Добавить ТГ-канал',
    h1_studio: 'Студия макетов 9:16', sub_studio: 'Настройте точное расположение элементов на холсте 1080×1920 — для кружков Telegram (работает сейчас) или для стримов 16:9',
    studio_sync_note: '● Настройки Кружков сразу сохраняются в живой рендер',
    st_cat_circle: '⭕ Кружки Telegram (1:1 → 9:16)', st_cat_stream: '🎬 Стримы и видео (16:9 → 9:16)',
    st_preset_name_lbl: 'Название шаблона:', st_preset_ph: 'Название шаблона', st_16x9_diag: 'Исходник 16:9 → как вырезается в 9:16:',
    diag_cam: '1. Вебка', diag_game: '2. Центр 9:16',
    st_stream_card1: '📐 1. Компоновка горизонтального видео 16:9', st_phase1_badge: '🟡 Для сервера нарезки',
    st_cam_ratio: 'Высота окна веб-камеры сверху (%)',
    st_ban_card: '📢 1. Верхний баннер (прозрачный или видео)', btn_upload_banner: '⬆️ Загрузить свой баннер', btn_reset_banner: '↩️ Стандартный',
    st_ban_y: 'Высота Y', st_x_off: 'Сдвиг X',
    st_circ_card: '⭕ 2. Кружок с видео (перетягивайте прямо в телефоне)', st_circ_size: 'Размер', st_circ_y: 'Позиция Y',
    st_corner_rad: 'Скругление углов', st_border_px: 'Белая рамка', st_shadow: 'Тень',
    st_bg_mus_card: '🎬 3. Фон 9:16, музыка и заголовок 0–3с', st_mus_pick: 'Музыкальный трек', st_bg_blur: 'Размытие фона',
    st_mus_vol: 'Громкость музыки', st_fade_s: 'Плавное затухание',
    btn_new_preset: '+ Новый шаблон', btn_del_preset: 'Удалить', btn_clone_preset: '📋 Клонировать', btn_save_changes: 'Сохранить изменения',
    btn_upload_test_circle: '⭕ Тест-кружок', btn_test_render_15s: '▶ Реальный тест-рендер (15с)',
    st_card3: '💬 2. Субтитры и заголовок-хук 0–3с', st_card5: '🛡️ Качество 1080p, метаданные и длительность',
    lm_gaming_t: '🎮 Игровой сплит', lm_gaming_d: 'Сверху вебка 16:9, снизу основной экран игры.',
    lm_talk_t: '🗣️ Авто-фокус', lm_talk_d: 'ИИ сам наводит камеру 9:16 на говорящего (подкаст/IRL).',
    lm_slime_t: '🍭 Сплит + Залипалка', lm_slime_d: 'Сверху видео 16:9, снизу гипно-клип из Ассетов.',
    badge_monet_safe: '✓ Монетизация OK', badge_reach_risk: '⚠️ Охваты (риск)',
    st_win_shape: 'Форма окна', shp_circle: 'Круг', shp_square: 'Квадрат', st_mirror: 'Отзеркалить',
    st_bg_pick: 'Фон 9:16 (для Кружков)', st_slime_pick: 'Видео-залипалка для нижней половины 9:16', st_subs_dyn: 'Субтитры по словам', st_font: 'Шрифт:',
    st_hook_on: 'Интригующий текст сверху (первые 0–3.2с рендера)', st_bg_dim: 'Затемнение фона', st_banner_scale: 'Масштаб',
    st_music_mode: 'Режим музыки', st_ducking: 'Приглушение при речи', st_uniquify: 'Свежие метаданные (без следов бота) и микро-сдвиг кадра',
    st_quality: 'Качество видео при сохранении', st_max_dur: 'Ограничение длины ролика (10–180с, для Shorts ≤ 59.4с)', st_editing: 'Редактируется:',
    ph_cam_title: 'Зона веб-камеры (верх)', ph_game_title: 'Игровая сцена 16:9',
    ph_focus_badge: 'АВТО-НАВЕДЕНИЕ 9:16', ph_slime_top: 'Основной клип 16:9', ph_slime_bot: '🍭 Залипалка снизу', ph_hook_sample: 'ДОСМОТРИ ДО КОНЦА 😱', ph_handle_cap: '@reelsfactory_pro • Новый клип',
    h1_queue: 'Очередь и календарь постов', sub_queue: 'Все ваши ролики в одном месте: на проверке, в расписании автопоста и готовые к выкладке в Телеграм',
    cal_hdr: '📅 Недельный календарь публикаций (все площадки и статусы)',
    view_list: 'Список', view_cal: 'Календарь', btn_purge: 'Очистить очередь...',
    qt_review: 'На проверке', qt_sched: 'В работе и графике', qt_manual: '📱 Готово для ТГ', qt_posted: 'Опубликовано', qt_failed: 'Ошибки', btn_bulk_approve: '✓ Одобрить все',
    h1_accounts: 'Аккаунты и доставка', sub_accounts: 'Куда публикуются готовые ролики и какой способ используется (API, Trial Reels или Ручной ТГ через бота)', btn_add_acc: '+ Подключить аккаунт',
    acc_multi_tip: 'Как работает мульти-постинг: один источник (ТГ-канал или стрим) можно привязать сразу к нескольким аккаунтам (Instagram + YouTube + VK). Для каждого профиля отдельно настраивается дневной лимит, шаблон из Студии и способ доставки.',
    h1_assets: 'Ассеты и залипалки', sub_assets: 'Реальная библиотека фонов 9:16, сплит-клипов («залипалок»), фоновой музыки и обложек Instagram',
    asset_tip: 'Нажмите ▶ на любой карточке для просмотра видео. Общие системные клипы занимают 0 МБ вашей квоты, а пользовательские загрузки хранятся на постоянном диске.',
    h1_settings: 'Настройки, безопасность и биллинг', sub_settings: 'Язык, часовой пояс, уведомления Telegram-бота, статус AI-модулей, лимиты и диагностика диска',
    set_ws_title: 'Рабочее пространство и язык', set_ws_name: 'Название проекта', set_ws_tz: 'Часовой пояс', set_ws_lang: 'Язык интерфейса', btn_save_settings: 'Сохранить настройки',
    set_tg_title: 'Telegram-бот помощник', set_tg_rev: 'Присылать ролики на проверку в Telegram', set_tg_man: 'Выдавать MP4 для ручной выкладки', set_tg_sum: 'Ежедневная сводка статистики',
    set_ai_title: 'AI-движки и временное облако', set_groq: 'Распознавание речи (Groq Whisper)', set_gemini: 'Оценка моментов (Gemini Flash-Lite)', set_r2: 'Временный хостинг для Instagram API (R2)',
    set_quotas_title: 'Лимиты и использование', q_acc_lbl: 'Подключённые аккаунты', q_asr_lbl: 'Минуты распознавания речи', q_disk_lbl: 'Личные загруженные клипы',
    set_storage_title: 'Диск сервера и системные логи', btn_clean_cache: 'Очистить кэш',
    ap_on: 'Автопилот: ВКЛ', ap_off: 'Автопилот: ПАУЗА', sz_on: 'Безопасные зоны: ВКЛ', sz_off: 'Безопасные зоны: ВЫКЛ',
    mod_imp_title: 'Добавить контент в работу', mod_imp_mp4: 'Загрузить свой MP4 (Работает)', mod_imp_vod: 'Ссылка на VOD (Скоро)',
    mod_imp_go: 'Загрузить и поставить в очередь', mod_vod_go: 'Сохранить VOD-ссылку',
    mod_src_title: 'Добавить источник контента', mod_src_targets: 'Целевые аккаунты (опционально)',
    mod_src_auto: 'Авто-сбор каждые 15 мин', mod_src_save: 'Сохранить источник',
    mod_acc_title: 'Подключить аккаунт', mod_acc_save: 'Создать профиль',
    mod_pre_title: 'Новый шаблон Студии', mod_pre_create: 'Создать',
    mod_clone_title: 'Клонировать очередь роликов', mod_clone_go: 'Скопировать очередь',
    days: ['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс', 'Без даты'],
    st_labels: { NEW: 'В очереди', PENDING_VOD: 'Ожидает VOD', PROCESSING: 'Рендерится', RENDERING: 'Рендерится', RENDERED: 'Отрендерено', QA_PASSED: 'QA пройден', NEEDS_REVIEW: 'На проверке', APPROVED: 'В графике', PUBLISHING: 'Публикуется', MANUAL_READY: 'Готов для ТГ', POSTED: 'Выложено', FAILED: 'Ошибка' }
  },
  en: {
    nav_overview: 'Overview', nav_sources: 'Sources', nav_studio: 'Template Studio',
    nav_queue: 'Queue & Posts', nav_accounts: 'Accounts', nav_assets: 'Asset Library', nav_settings: 'Settings',
    mob_overview: 'Overview', mob_sources: 'Sources', mob_studio: 'Studio', mob_queue: 'Queue', mob_more: 'More',
    legacy_link: 'Classic Studio (/)', tg_bot_ok: 'Telegram Bot Connected', tg_bot_no: 'Bot Not Configured', tg_bot_checking: 'Checking bot...',
    btn_add_content: '+ Add Content', worker_ready: 'Worker: ready', worker_busy: 'Rendering clip',
    h1_overview: 'Overview', sub_overview: 'Pipeline status from sources → 9:16 layout → publishing queue today',
    btn_guide_toggle: 'How it works?', guide_badge: 'WORKFLOW', guide_title: 'How videos move from sources to social platforms in 4 steps', hide: 'Hide',
    badge_live_now: 'Live Now',
    g_s1_t: '1. Video Sources', g_s1_d: 'Telegram circle channels and custom MP4 uploads work live now. Twitch/Kick stream auto-slicing is coming soon.',
    g_s2_t: '2. Template Studio', g_s2_d: 'TG Circle + 9:16 BG renders live today; Gaming Split, Auto-Focus & Satisfying Split preview the upcoming slicer.',
    g_s3_t: '3. Queue & Review', g_s3_d: 'Every video lives here: rendering, waiting for review, scheduled, or ready for manual Telegram delivery.',
    g_s4_t: '4. Accounts & Delivery', g_s4_d: 'Connect Instagram (API / Trial Reels), YouTube Shorts, VK, or choose Manual TG push without automated posting.',
    ph_quick_vod: 'Save Twitch / Kick / YouTube stream / VOD URL (auto-cut coming soon)...', notif_title: 'Events & Alerts',
    btn_find_highlights: 'Save VOD URL', btn_scan_tg: '⚡ Scan TG Circles', btn_upload_mp4: '⬆️ Upload MP4', btn_manage_tg: 'My TG Channels →',
    kpi_highlights: 'Stream Highlights', kpi_open_triage: 'Review Highlights →', kpi_review: 'Ready for Review', kpi_open_queue: 'Open Queue →',
    kpi_scheduled: 'Scheduled Today', kpi_sources: 'Active Sources',
    sec_attention: 'Needs Attention', sec_timeline: 'Today Timeline',
    h1_sources: 'Sources & Highlights', sub_sources: 'Video inputs: live Telegram circle channels or upcoming Twitch / Kick / YouTube stream clipping',
    btn_add_source: '+ Add Source', btn_collect_tg_short: '⚡ Scan Circles', btn_mp4_short: '⬆️ Upload MP4',
    tab_streamers: '🎮 Streamers & VOD (Soon)', tab_tg_channels: '⭕ Telegram Channels (Live)',
    flt_all: 'All', flt_unique: 'Unique Only', flt_quiet: '🤫 Quiet Moments',
    src_tg_live_badge: '🟢 Live Now', src_tg_live_desc: 'Connected public @channels automatically sync with the scraper. Click Run Scan or turn on Autopilot to render new circles to 9:16.',
    btn_run_collect_now: '⚡ Run Scan Now',
    src_vod_demo_badge: '🟡 Demo Preview • Coming Soon', src_vod_demo_desc: 'You can bookmark streamers & VOD links and test highlight triage. Below is how a 4-hour VOD gets processed step by step; live Twitch/Kick recording activates when the auto-clipping worker server is connected.',
    vod_pipe_title: '⚙️ Stream / VOD Processing Pipeline', vod_route_lbl: 'Distribution: Cross-post YouTube + IG + VK',
    vp_s1_t: '1. VOD Scan', vp_s1_d: 'Reads full stream duration (4h+), FPS, and 16:9 webcam layout.',
    vp_s2_t: '2. Spikes + Quiet', vp_s2_d: 'Detects ×2.5+ chat bursts & quiet high-tension clutches.',
    vp_s3_t: '3. AI Scene Scoring', vp_s3_d: 'Transcribes speech & selects 8–15 clips with 0–3s hook + payoff.',
    vp_s4_t: '4. No Duplicates', vp_s4_d: 'Checks against published clips; shifts timestamp ±3s if crowded.',
    vp_s5_t: '5. 9:16 Export', vp_s5_d: 'Applies your Studio template → distributes to YouTube / IG / VK.',
    vod_saved_hdr: 'Saved Streamers & VOD Links',
    demo_cands_badge: '🟡 Demo Highlight Samples',
    demo_cands_note: 'Fixed sample highlights are shown below for preview (NOT parsed from your pasted VOD URL).',
    tg_donors_title: 'Telegram Donor Channels', tg_donors_sub: 'Automated circle video collection with disk buffer guard and deduplication', btn_add_tg: '+ Add TG Channel',
    h1_studio: 'Template & Layout Studio', sub_studio: 'Configure exact 1080×1920 placement — for Telegram circles (live today) or 16:9 streams',
    studio_sync_note: '● Circle preset changes sync directly to live renderer',
    st_cat_circle: '⭕ Telegram Circles (1:1 → 9:16)', st_cat_stream: '🎬 Streams & Video (16:9 → 9:16)',
    st_preset_name_lbl: 'Preset Name:', st_preset_ph: 'Preset name', st_16x9_diag: '16:9 Source → how 9:16 frames are cropped:',
    diag_cam: '1. Webcam', diag_game: '2. 9:16 Center',
    st_stream_card1: '📐 1. 16:9 Horizontal Video Layout', st_phase1_badge: '🟡 For Slicer Server',
    st_cam_ratio: 'Top Webcam Height (%)',
    st_ban_card: '📢 1. Top Banner (Alpha PNG or Video)', btn_upload_banner: '⬆️ Upload Banner', btn_reset_banner: '↩️ Default',
    st_ban_y: 'Position Y', st_x_off: 'Offset X',
    st_circ_card: '⭕ 2. Circle Window (drag directly inside phone)', st_circ_size: 'Size', st_circ_y: 'Position Y',
    st_corner_rad: 'Corner Radius', st_border_px: 'White Border', st_shadow: 'Shadow',
    st_bg_mus_card: '🎬 3. 9:16 Background, Music & 0–3s Hook', st_mus_pick: 'Music Track', st_bg_blur: 'Background Blur',
    st_mus_vol: 'Music Volume', st_fade_s: 'End Fade',
    btn_new_preset: '+ New Preset', btn_del_preset: 'Delete', btn_clone_preset: '📋 Clone', btn_save_changes: 'Save Changes',
    btn_upload_test_circle: '⭕ Test Circle', btn_test_render_15s: '▶ Real Test Render (15s)',
    st_card3: '💬 2. Dynamic Captions & 0–3s Hook', st_card5: '🛡️ 1080p Quality, Metadata & Duration',
    lm_gaming_t: '🎮 Gaming Split', lm_gaming_d: 'Top 16:9 webcam crop, bottom gameplay viewport.',
    lm_talk_t: '🗣️ Speaker Auto-Focus', lm_talk_d: 'AI tracks the active speaker in vertical 9:16.',
    lm_slime_t: '🍭 Split + Satisfying', lm_slime_d: 'Top 16:9 video, bottom ASMR/parkour clip from Assets.',
    badge_monet_safe: '✓ Monetization OK', badge_reach_risk: '⚠️ Reach Only (Risk)',
    st_win_shape: 'Window Shape', shp_circle: 'Circle', shp_square: 'Square', st_mirror: 'Mirror Video',
    st_bg_pick: '9:16 Background', st_slime_pick: 'Satisfying Bottom Clip', st_subs_dyn: 'Dynamic Captions', st_font: 'Font:',
    st_hook_on: 'Top Hook Text (0–3.2s render)', st_bg_dim: 'Background Dim', st_banner_scale: 'Scale',
    st_music_mode: 'Music Mode', st_ducking: 'Speech Ducking', st_uniquify: 'Fresh Metadata & Subtle Geometry Shift',
    st_quality: 'Encode Quality', st_max_dur: 'Max Duration (10–180s, Shorts ≤ 59.4s)', st_editing: 'Editing:',
    ph_cam_title: 'Webcam Zone (Top)', ph_game_title: '16:9 Gameplay Scene',
    ph_focus_badge: 'AUTO TRACKING 9:16', ph_slime_top: 'Main 16:9 Clip', ph_slime_bot: '🍭 Satisfying Bottom', ph_hook_sample: 'WATCH TILL THE END 😱', ph_handle_cap: '@reelsfactory_pro • New clip',
    h1_queue: 'Queue & Calendar', sub_queue: 'All videos in one place: pending review, scheduled autopost and ready for manual Telegram delivery',
    cal_hdr: '📅 Weekly Publishing Calendar (all platforms & statuses)',
    view_list: 'List', view_cal: 'Calendar', btn_purge: 'Clear Queue...',
    qt_review: 'Needs Review', qt_sched: 'Processing & Scheduled', qt_manual: '📱 Ready for TG', qt_posted: 'Published', qt_failed: 'Failed', btn_bulk_approve: '✓ Approve All',
    h1_accounts: 'Accounts & Delivery', sub_accounts: 'Where finished videos are published (API Auto, Trial Reels, or Manual Telegram Push)', btn_add_acc: '+ Connect Account',
    acc_multi_tip: 'Multi-platform routing: a single source (Telegram channel or stream) can feed multiple accounts (Instagram + YouTube + VK). Configure daily limits, Studio presets, and delivery mode per account.',
    h1_assets: 'Asset Library', sub_assets: '9:16 backgrounds, satisfying split clips, background music tracks and IG covers',
    asset_tip: 'Click ▶ on any card to watch a preview. Shared system clips use 0 MB of your quota; your uploads stay on persistent storage.',
    h1_settings: 'Settings & Billing', sub_settings: 'Language, timezone, Telegram companion alerts, AI engine status, quotas and server disk',
    set_ws_title: 'Workspace & Language', set_ws_name: 'Workspace Name', set_ws_tz: 'Timezone', set_ws_lang: 'Interface Language', btn_save_settings: 'Save Settings',
    set_tg_title: 'Telegram Companion Bot', set_tg_rev: 'Send clips needing review to Telegram', set_tg_man: 'Send MP4s for manual upload', set_tg_sum: 'Daily performance summary',
    set_ai_title: 'AI Engines & Temporary CDN', set_groq: 'Speech-to-Text (Groq Whisper)', set_gemini: 'Clip Scoring (Gemini Flash-Lite)', set_r2: 'Temporary Hosting for IG API (R2)',
    set_quotas_title: 'Quotas & Usage', q_acc_lbl: 'Connected Accounts', q_asr_lbl: 'Speech-to-Text Minutes', q_disk_lbl: 'Personal Uploaded Clips',
    set_storage_title: 'Server Storage & System Logs', btn_clean_cache: 'Clean Temp Cache',
    ap_on: 'Autopilot: ON', ap_off: 'Autopilot: PAUSED', sz_on: 'Safe Zones: ON', sz_off: 'Safe Zones: OFF',
    mod_imp_title: 'Add Content to Queue', mod_imp_mp4: 'Upload Custom MP4 (Live)', mod_imp_vod: 'VOD / Stream Link (Soon)',
    mod_imp_go: 'Upload & Queue Render', mod_vod_go: 'Save VOD Link',
    mod_src_title: 'Add Content Source', mod_src_targets: 'Target Accounts (optional)',
    mod_src_auto: 'Auto-collect every 15 min', mod_src_save: 'Save Source',
    mod_acc_title: 'Connect Social Account', mod_acc_save: 'Create Profile',
    mod_pre_title: 'New Studio Preset', mod_pre_create: 'Create',
    mod_clone_title: 'Clone Ready Queue', mod_clone_go: 'Clone Queue',
    days: ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun', 'No Date'],
    st_labels: { NEW: 'Queued', PENDING_VOD: 'Awaiting VOD', PROCESSING: 'Rendering', RENDERING: 'Rendering', RENDERED: 'Rendered', QA_PASSED: 'QA Passed', NEEDS_REVIEW: 'Needs Review', APPROVED: 'Scheduled', PUBLISHING: 'Publishing', MANUAL_READY: 'Manual TG', POSTED: 'Published', FAILED: 'Failed' }
  }
};

function t(k) { return (I18N[STATE.lang] && I18N[STATE.lang][k]) || I18N.ru[k] || k; }
function fmtSecToHMS(sec) {
  const s = Math.max(0, Math.floor(Number(sec) || 0));
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), r = s % 60;
  return `${String(h).padStart(2,'0')}:${String(m).padStart(2,'0')}:${String(r).padStart(2,'0')}`;
}

function renderHeaderStatus() {
  const apBtn = document.getElementById('autopilotBtn');
  const apTxt = document.getElementById('autopilotTxt');
  const apMob = document.getElementById('autopilotTxtMob');
  const apDot = document.getElementById('autopilotDot');
  if (apTxt) apTxt.textContent = STATE.autopilot ? t('ap_on') : t('ap_off');
  if (apMob) apMob.textContent = STATE.autopilot ? (STATE.lang==='en'?'ON':'ВКЛ') : (STATE.lang==='en'?'OFF':'ПАУЗА');
  if (apBtn) {
    apBtn.className = STATE.autopilot
      ? 'flex items-center gap-1.5 px-2.5 sm:px-3 py-1.5 rounded-full bg-success/10 border border-success/25 text-success text-[12px] font-medium hover:bg-hoverbg transition-all whitespace-nowrap'
      : 'flex items-center gap-1.5 px-2.5 sm:px-3 py-1.5 rounded-full bg-hoverbg border border-hairline text-txtmuted text-[12px] font-medium hover:bg-hoverbg/80 transition-all whitespace-nowrap';
  }
  if (apDot) apDot.className = `w-2 h-2 rounded-full shrink-0 ${STATE.autopilot ? 'bg-success' : 'bg-txtmuted'}`;

  const wTxt = document.getElementById('workerTxt');
  const wDot = document.getElementById('workerDot');
  if (wTxt) {
    wTxt.textContent = STATE.worker.busy
      ? `${t('worker_busy')} #${STATE.worker.active_clip_id} (${STATE.worker.queued_count})`
      : t('worker_ready');
  }
  if (wDot) wDot.className = `w-2 h-2 rounded-full ${STATE.worker.busy ? 'bg-accent animate-pulse' : 'bg-success'}`;
}

function applyLang(lang) {
  STATE.lang = lang === 'en' ? 'en' : 'ru';
  document.documentElement.lang = STATE.lang;
  document.title = STATE.lang === 'en' ? 'Reels Factory PRO — Studio v2' : 'Reels Factory PRO — Студия v2';
  document.querySelectorAll('[data-i18n]').forEach(el => { el.textContent = t(el.getAttribute('data-i18n')); });
  document.querySelectorAll('[data-i18n-ph]').forEach(el => { el.setAttribute('placeholder', t(el.getAttribute('data-i18n-ph'))); });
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
  renderHeaderStatus();
}

async function setLang(lang) {
  STATE.localeSeq += 1;
  applyLang(lang);
  try {
    await api('/api/v2/settings/workspace', 'PATCH', { locale: STATE.lang });
  } catch (e) { showToast(e.message); }
  if (STATE.screen === 'overview') loadOverview();
  else if (STATE.screen === 'sources') loadSources();
  else if (STATE.screen === 'studio') {
    syncStudioCategoryUI((getActivePreset().layout_mode || 'circle_bg') === 'circle_bg');
    syncStudioPreview();
  }
  else if (STATE.screen === 'queue') loadQueue();
  else if (STATE.screen === 'accounts') loadAccounts();
  else if (STATE.screen === 'assets') renderAssetsGrid();
  else if (STATE.screen === 'settings') loadSettings();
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
  if (!res.ok) {
    const det = Array.isArray(data.detail)
      ? data.detail.map(x => x.msg || JSON.stringify(x)).join('; ')
      : (typeof data.detail === 'object' && data.detail ? JSON.stringify(data.detail) : data.detail);
    throw new Error(det || `HTTP ${res.status}`);
  }
  return data;
}

function showToast(msg) {
  const box = document.getElementById('toastBox');
  box.textContent = String(msg || '');
  box.classList.remove('hidden');
  clearTimeout(window._toastTimer);
  window._toastTimer = setTimeout(() => box.classList.add('hidden'), 3600);
}

function toggleWorkflowGuide() {
  const card = document.getElementById('workflowGuideCard');
  card.classList.toggle('hidden');
  try { localStorage.setItem('rf_v2_hide_guide', card.classList.contains('hidden') ? '1' : '0'); } catch (e) {}
}

function toggleNotifPopover() {
  document.getElementById('notifPopover').classList.toggle('hidden');
}

function openVideoModal(title, url) {
  document.getElementById('videoModalTitle').textContent = title || 'Предпросмотр';
  document.getElementById('imageModalViewer').classList.add('hidden');
  const p = document.getElementById('videoModalPlayer');
  p.classList.remove('hidden');
  p.src = url;
  document.getElementById('videoModal').classList.remove('hidden');
  p.play().catch(() => {});
}
function openImageModal(title, url) {
  document.getElementById('videoModalTitle').textContent = title || 'Предпросмотр';
  const p = document.getElementById('videoModalPlayer');
  p.pause(); p.removeAttribute('src'); p.classList.add('hidden');
  const img = document.getElementById('imageModalViewer');
  img.src = url;
  img.classList.remove('hidden');
  document.getElementById('videoModal').classList.remove('hidden');
}
function closeVideoModal() {
  const p = document.getElementById('videoModalPlayer');
  p.pause(); p.removeAttribute('src'); p.load();
  document.getElementById('videoModal').classList.add('hidden');
}

function pauseAllMedia() {
  const cv = document.getElementById('phoneCircleVideo');
  const sv = document.getElementById('phoneSlimeVideo');
  if (cv) cv.pause();
  if (sv) sv.pause();
  document.querySelectorAll('#assetsGrid audio').forEach(a => { a.pause(); });
}

const VALID_SCREENS = new Set(['overview', 'sources', 'studio', 'queue', 'accounts', 'assets', 'settings']);
function goScreen(scr, subOpt = null) {
  if (!VALID_SCREENS.has(scr)) scr = 'overview';
  if (STATE.screen !== scr) pauseAllMedia();
  STATE.screen = scr;
  document.getElementById('notifPopover').classList.add('hidden');
  document.querySelectorAll('.screen-pane').forEach(p => p.classList.toggle('active', p.id === `scr-${scr}`));
  document.querySelectorAll('.nav-item').forEach(btn => {
    const active = btn.dataset.nav === scr;
    btn.className = `nav-item flex items-center justify-between gap-2 px-3 py-2.5 rounded-xl text-[13px] font-medium transition-all text-left ${active ? 'bg-accent/15 text-accent' : 'text-txtmuted hover:bg-hoverbg hover:text-txtprimary'}`;
  });
  document.querySelectorAll('.mob-nav-item').forEach(btn => {
    const a = btn.dataset.mobNav === scr;
    btn.className = `mob-nav-item flex flex-col items-center gap-0.5 text-[10px] ${a ? 'text-accent' : 'text-txtmuted'}`;
  });
  const activeNav = document.querySelector(`[data-nav="${scr}"] [data-i18n]`);
  if (activeNav) document.getElementById('topBreadcrumb').textContent = activeNav.textContent;

  if (scr === 'overview') loadOverview();
  if (scr === 'sources') switchSourceMode(subOpt === 'streamers' ? 'streamers' : (subOpt === 'tg' ? 'tg' : STATE.sourceMode));
  if (scr === 'studio') loadStudio();
  if (scr === 'queue') {
    if (subOpt) { STATE._autoPickQueue = false; syncQueueTabUI(subOpt); }
    loadQueue();
  }
  if (scr === 'accounts') loadAccounts();
  if (scr === 'assets') loadAssets();
  if (scr === 'settings') loadSettings();
}

function updateLiveClock(tzName) {
  try {
    STATE.lastTz = tzName || STATE.lastTz || 'Europe/Moscow';
    const fmt = new Intl.DateTimeFormat(STATE.lang === 'en' ? 'en-US' : 'ru-RU', { timeZone: STATE.lastTz, hour: '2-digit', minute: '2-digit', day: '2-digit', month: '2-digit' });
    document.getElementById('liveClock').textContent = `${fmt.format(new Date())} (${STATE.lastTz})`;
  } catch (e) {}
}

async function loadOverview() {
  const seq = ++STATE.reqSeq.overview;
  const startLocaleSeq = STATE.localeSeq;
  try {
    const d = await api('/api/v2/overview');
    if (seq !== STATE.reqSeq.overview) return;
    const ws = d.workspace || {};
    if (startLocaleSeq === STATE.localeSeq && ws.locale && ws.locale !== STATE.lang) {
      applyLang(ws.locale);
    }
    const tz = ws.timezone || 'Europe/Moscow';
    document.getElementById('timelineTz').textContent = tz;
    updateLiveClock(tz);

    if (d.onboarding_needed) {
      document.getElementById('workflowGuideCard').classList.remove('hidden');
    }

    document.getElementById('kpiHighlights').textContent = d.kpis.stream_highlights;
    document.getElementById('kpiReview').textContent = d.kpis.ready_for_review;
    document.getElementById('kpiScheduled').textContent = `${d.kpis.scheduled_today} / ${d.kpis.daily_cap}`;
    const sbd = d.kpis.scheduled_breakdown || {};
    document.getElementById('kpiSchedBreakdown').textContent = `IG: ${sbd.ig||0} • YT: ${sbd.yt||0} • VK: ${sbd.vk||0} • ТГ: ${sbd.manual_tg||0}`;
    document.getElementById('kpiSources').textContent = `${d.kpis.live_streams} Live • ${d.kpis.tg_channels} TG`;

    const hasSources = (d.kpis.live_streams + d.kpis.tg_channels) > 0;
    document.getElementById('kpiSourcesDot').className = `w-1.5 h-1.5 rounded-full ${hasSources ? 'bg-success' : 'bg-warning'}`;
    document.getElementById('kpiSourcesSubTxt').textContent = hasSources
      ? (STATE.lang === 'en' ? 'Channels configured' : 'Каналы подключены')
      : (STATE.lang === 'en' ? 'Add first source' : 'Добавьте первый источник');

    const qBadge = document.getElementById('navQueueBadge');
    qBadge.textContent = d.kpis.queue_badge;
    qBadge.classList.toggle('hidden', !(d.kpis.queue_badge > 0));

    const lBadge = document.getElementById('navLiveBadge');
    lBadge.querySelector('span:last-child').textContent = `${d.kpis.live_streams} Live`;
    if (d.kpis.live_streams > 0) {
      lBadge.className = 'shrink-0 whitespace-nowrap flex items-center gap-1 px-2 py-0.5 rounded-full bg-success/10 border border-success/20 text-success text-[10px] tabular-nums';
      document.getElementById('navLiveDot').className = 'w-1.5 h-1.5 rounded-full bg-success animate-pulse';
    } else {
      lBadge.className = 'shrink-0 whitespace-nowrap flex items-center gap-1 px-2 py-0.5 rounded-full bg-inset border border-hairline text-txtmuted text-[10px] tabular-nums';
      document.getElementById('navLiveDot').className = 'w-1.5 h-1.5 rounded-full bg-txtmuted';
    }

    document.getElementById('sideStorageTxt').textContent = `${d.storage.used_gb} / ${d.storage.quota_gb} GB`;
    document.getElementById('sideStoragePct').textContent = `${d.storage.pct}%`;
    document.getElementById('sideStorageBar').style.width = `${d.storage.pct}%`;

    const tgPill = document.getElementById('sideTgBotPill');
    const tgTxt = document.getElementById('sideTgBotTxt');
    if (d.bot_configured) {
      tgPill.className = 'flex items-center justify-center gap-1.5 px-2.5 py-1.5 rounded-full bg-success/10 border border-success/20 text-success text-[11px] whitespace-nowrap';
      tgTxt.textContent = t('tg_bot_ok');
    } else {
      tgPill.className = 'flex items-center justify-center gap-1.5 px-2.5 py-1.5 rounded-full bg-warning/10 border border-warning/25 text-warning text-[11px] whitespace-nowrap';
      tgTxt.textContent = t('tg_bot_no');
    }

    STATE.autopilot = Boolean(d.autopilot);
    STATE.worker = d.worker || { busy: false };
    renderHeaderStatus();

    const alerts = d.alerts || [];
    document.getElementById('alertsCountPill').textContent = `${alerts.length}`;
    document.getElementById('notifDot').classList.toggle('hidden', alerts.length === 0 || alerts[0].id === 'all_ok');

    const dotColor = lvl => lvl === 'critical' ? 'bg-critical' : (lvl === 'warning' ? 'bg-warning' : (lvl === 'success' ? 'bg-success' : 'bg-accent'));
    document.getElementById('notifList').innerHTML = alerts.map(a => `
      <button data-goto="${escapeHtml(a.target_screen)}" data-gotosub="${escapeHtml(a.target_sub || '')}" class="notif-cta inset-box p-2.5 text-left hover:bg-hoverbg flex items-start gap-2">
        <span class="mt-1 w-2 h-2 rounded-full shrink-0 ${dotColor(a.level)}"></span>
        <div><div class="font-medium text-txtprimary">${escapeHtml(a.title)}</div><div class="text-txtmuted">${escapeHtml(a.subtitle)}</div></div>
      </button>`).join('');

    document.getElementById('alertsList').innerHTML = alerts.map(a => `
      <div class="inset-box p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3 hover:bg-hoverbg transition-all">
        <div class="flex items-start gap-3">
          <span class="mt-1.5 w-2 h-2 rounded-full shrink-0 ${dotColor(a.level)}"></span>
          <div><div class="text-[14px]">${escapeHtml(a.title)}</div><div class="text-[12px] text-txtmuted mt-0.5">${escapeHtml(a.subtitle)}</div></div>
        </div>
        <button data-goto="${escapeHtml(a.target_screen)}" data-gotosub="${escapeHtml(a.target_sub || '')}" class="alert-cta shrink-0 px-3.5 py-1.5 rounded-full bg-elevated border border-hairline hover:bg-hoverbg text-[12px] font-medium">${escapeHtml(a.cta)}</button>
      </div>`).join('');

    const tl = document.getElementById('timelineList');
    tl.innerHTML = d.timeline.length ? d.timeline.map(it => `
      <button data-tlsub="${it.status === 'MANUAL_READY' ? 'manual_ready' : 'scheduled'}" class="tl-row-btn w-full py-3 flex items-center justify-between text-[13px] text-left hover:bg-hoverbg/50 px-2 rounded-lg transition-all">
        <div class="flex items-center gap-3 min-w-0">
          <span class="tabular-nums font-medium w-12 shrink-0">${escapeHtml(it.time)}</span>
          <span class="w-7 h-7 rounded-lg bg-inset border border-hairline flex items-center justify-center text-[10px] font-bold shrink-0">${escapeHtml(it.platform.slice(0,2).toUpperCase())}</span>
          <div class="min-w-0"><div class="truncate font-medium">@${escapeHtml(it.account)}</div><div class="text-txtmuted text-[11px] truncate">${escapeHtml(it.platform)}</div></div>
        </div>
        <span class="shrink-0 px-2.5 py-0.5 rounded-full text-[11px] ${it.delivery === 'Manual TG' ? 'bg-hoverbg text-txtmuted' : 'bg-accent/15 text-accent'}">${escapeHtml(it.delivery === 'Manual TG' && STATE.lang === 'ru' ? 'Ручной ТГ' : it.delivery)}</span>
      </button>`).join('') : `<div class="py-6 text-center text-[13px] text-txtmuted">${STATE.lang==='en'?'No scheduled posts yet':'На сегодня публикаций пока нет'}</div>`;
  } catch (e) { showToast(e.message); }
}

document.getElementById('alertsList').addEventListener('click', ev => {
  const btn = ev.target.closest('.alert-cta');
  if (btn && btn.dataset.goto) goScreen(btn.dataset.goto, btn.dataset.gotosub || null);
});
document.getElementById('notifList').addEventListener('click', ev => {
  const btn = ev.target.closest('.notif-cta');
  if (btn && btn.dataset.goto) goScreen(btn.dataset.goto, btn.dataset.gotosub || null);
});
document.getElementById('timelineList').addEventListener('click', ev => {
  const btn = ev.target.closest('.tl-row-btn');
  if (btn) goScreen('queue', btn.dataset.tlsub || 'scheduled');
});

async function toggleAutopilot() {
  try {
    const nextVal = !STATE.autopilot;
    await api('/api/autopilot', 'POST', { autopilot: nextVal });
    showToast(nextVal ? t('ap_on') : t('ap_off'));
    loadOverview();
  } catch (e) { showToast(e.message); }
}

async function collectTgNow() {
  try {
    showToast(STATE.lang === 'en' ? 'Scanning Telegram channels...' : 'Запускаем сбор кружков из Telegram-каналов...');
    const r = await api('/api/v2/sources/collect-tg', 'POST');
    showToast(r.message || `Собрано: ${r.collected || 0}`);
    loadOverview();
    if (STATE.screen === 'sources') loadSources();
  } catch (e) { showToast(e.message); }
}

async function quickScanVod() {
  const inp = document.getElementById('quickVodUrl');
  const url = inp.value.trim();
  if (!url) return showToast(STATE.lang === 'en' ? 'Paste a Twitch, Kick, or YouTube URL' : 'Вставьте ссылку на Twitch, Kick или YouTube');
  const fd = new FormData(); fd.append('url', url);
  try {
    const r = await api('/api/v2/sources/scan-vod', 'POST', fd);
    inp.value = '';
    showToast(r.message || 'Сохранено');
    goScreen('sources', 'streamers');
  } catch (e) { showToast(e.message); }
}

function switchSourceMode(mode) {
  STATE.sourceMode = mode;
  document.getElementById('srcPaneStreamers').classList.toggle('hidden', mode !== 'streamers');
  document.getElementById('srcPaneStreamers').classList.toggle('flex', mode === 'streamers');
  document.getElementById('srcPaneTg').classList.toggle('hidden', mode !== 'tg');
  document.getElementById('srcPaneTg').classList.toggle('flex', mode === 'tg');
  document.getElementById('triageFilterGroup').classList.toggle('hidden', mode !== 'streamers');
  document.getElementById('triageFilterGroup').classList.toggle('flex', mode === 'streamers');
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
  const seq = ++STATE.reqSeq.sources;
  try {
    const [d, preRes, accRes] = await Promise.all([api('/api/v2/sources'), api('/api/v2/presets'), api('/api/v2/accounts')]);
    if (seq !== STATE.reqSeq.sources) return;
    STATE.sourcesCache = d.sources || [];
    const streamers = STATE.sourcesCache.filter(s => s.source_type !== 'tg_channel');
    const tgChans = STATE.sourcesCache.filter(s => s.source_type === 'tg_channel');
    const presets = preRes.presets || [];
    const accounts = accRes.accounts || [];

    document.getElementById('srcTabTg').textContent = `${STATE.lang==='en'?'⭕ Telegram Channels':'⭕ Telegram-каналы'} (${tgChans.length})`;
    document.getElementById('srcTabStreamers').textContent = `${STATE.lang==='en'?'🎮 Streamers & VOD (Soon)':'🎮 Стримеры и VOD (Скоро)'} (${streamers.length})`;

    const nonDemoVod = streamers.find(s => !s.is_demo) || streamers[0];
    const pipeUrlEl = document.getElementById('vodPipeActiveUrl');
    if (pipeUrlEl) {
      pipeUrlEl.textContent = nonDemoVod
        ? (STATE.lang === 'en' ? `Saved URL: ${nonDemoVod.handle_or_url} • Bookmarked for upcoming VOD auto-clipper` : `Сохранённая ссылка: ${nonDemoVod.handle_or_url} • Сохранена для будущего сервера авто-нарезки`)
        : (STATE.lang === 'en' ? 'Example: twitch.tv/streamer/videos/21849012 • Duration: 4h 18m (16:9 1080p)' : 'Пример: twitch.tv/streamer/videos/21849012 • Длительность: 4ч 18м (16:9 1080p)');
    }

    document.getElementById('streamersStrip').innerHTML = streamers.length ? streamers.map(s => `
      <div class="bento-card p-4 flex items-center justify-between gap-3">
        <div class="min-w-0">
          <div class="text-[13px] font-semibold truncate">${escapeHtml(s.source_type.toUpperCase())} • ${escapeHtml(s.display_name)}</div>
          <div class="text-[11px] text-txtmuted mt-0.5 truncate">${escapeHtml(s.handle_or_url)}</div>
        </div>
        <div class="flex items-center gap-2 shrink-0">
          <span class="px-2.5 py-1 rounded-full text-[11px] whitespace-nowrap bg-inset text-txtmuted">${s.is_demo ? (STATE.lang==='en'?'Demo':'Демо') : (STATE.lang==='en'?'Saved':'Сохранён')}</span>
          <button data-del-src="${Number(s.id)}" class="del-src-btn text-txtmuted hover:text-critical text-[13px]">✕</button>
        </div>
      </div>`).join('') : `<div class="col-span-full bento-card p-6 text-center text-txtmuted text-[13px]">${STATE.lang==='en'?'No streamers saved yet':'Нет сохранённых стримеров'}</div>`;

    let cands = d.candidates || [];
    if (STATE.candFilter === 'unique') cands = cands.filter(c => c.collision_count === 0);
    if (STATE.candFilter === 'quiet') cands = cands.filter(c => c.is_quiet_clutch);

    const preOpts = presets.map(p => `<option value="${escapeHtml(p.preset_key)}">${escapeHtml(p.name)}</option>`).join('');
    const accOpts = accounts.map(a => `<option value="${escapeHtml(a.account_key)}">${escapeHtml(a.handle)}</option>`).join('') || '<option value="acc1">@acc1</option>';
    const durUnit = STATE.lang === 'en' ? 's' : 'с';

    document.getElementById('candidatesList').innerHTML = cands.length ? cands.map(c => {
      const ch = c.checklist || {};
      const colBadge = c.collision_count > 0
        ? `<span class="px-2.5 py-1 rounded-full bg-warning/15 text-warning border border-warning/30 text-[11px]">⚠️ ${Number(c.collision_count)} ${STATE.lang==='en'?'others clipped — shift ±3s':'уже вырезали — сдвиньте ±3с'}</span>`
        : `<span class="px-2.5 py-1 rounded-full bg-success/15 text-success border border-success/25 text-[11px]">✅ ${STATE.lang==='en'?'Unique (0 collisions)':'Уникально (0 повторов)'}</span>`;
      const bars = (c.sparkline || [15,25,60,95,40]).map(v => `<div class="flex-1 rounded-t ${v > 75 ? 'bg-success' : 'bg-accent/70'}" style="height:${Math.max(12, Number(v))}%"></div>`).join('');
      const okBadge = (flag, okLbl, warnLbl) => `<div class="inset-box px-3 py-1.5 ${flag !== false ? 'text-success' : 'text-warning'}">${flag !== false ? '✅ ' + okLbl : '⚠️ ' + warnLbl}</div>`;
      return `
      <div class="bento-card p-5 grid grid-cols-1 lg:grid-cols-12 gap-5" id="candCard_${Number(c.id)}">
        <div class="lg:col-span-4 flex flex-col gap-3">
          <div class="h-44 rounded-2xl bg-black border border-hairline relative flex items-center justify-center overflow-hidden">
            <img src="/api/v2/assets/sample-frame/sample_stream_16x9.jpg" alt="" class="w-full h-full object-cover opacity-80" />
            <span class="absolute top-2.5 left-2.5 px-2 py-0.5 rounded-full bg-black/80 text-warning border border-warning/30 text-[10px]">${STATE.lang==='en'?'Demo Example':'Демо-пример'}</span>
            <span class="absolute bottom-2.5 right-2.5 px-2.5 py-0.5 rounded-full bg-black/80 text-[11px] tabular-nums">${Number(c.duration_s)}${durUnit}</span>
          </div>
          <div class="inset-box p-3">
            <div class="flex justify-between text-[11px] text-txtmuted mb-2"><span>${STATE.lang==='en'?'Chat Activity Spike':'Всплеск чата и звука'}</span><span class="text-success tabular-nums">×${Number(c.peak_chat_zscore)}</span></div>
            <div class="h-8 flex items-end gap-1">${bars}</div>
          </div>
        </div>
        <div class="lg:col-span-8 flex flex-col justify-between gap-3">
          <div class="flex flex-wrap items-center gap-2">
            <span class="px-2.5 py-1 rounded-full bg-success/15 text-success text-[11px] font-medium">${escapeHtml(c.rank_label)}</span>
            <span class="px-2.5 py-1 rounded-full bg-inset border border-hairline text-[11px] tabular-nums">${Number(c.peak_chat_cpm)} ${STATE.lang==='en'?'msg/m':'сообщ/мин'}</span>
            <span class="px-2.5 py-1 rounded-full bg-inset border border-hairline text-[11px] tabular-nums">+${Number(c.peak_audio_db)} dB</span>
            ${colBadge}
          </div>
          <div class="grid grid-cols-2 gap-2 text-[12px]">
            ${okBadge(ch.hook_ok, STATE.lang==='en'?'0-3s Hook OK':'Хук 0–3с', STATE.lang==='en'?'Weak Hook':'Слабый хук')}
            ${okBadge(ch.payoff_ok, STATE.lang==='en'?'Complete Ending':'Финал закончен', STATE.lang==='en'?'Abrupt End':'Рваный финал')}
            ${okBadge(ch.speaker_ok, STATE.lang==='en'?'Speaker Visible':'Спикер в кадре', STATE.lang==='en'?'No Face':'Без лица')}
            ${okBadge(ch.no_dmca, STATE.lang==='en'?'Clean Audio':'Чистый звук', STATE.lang==='en'?'Music Copyright':'Риск музыки')}
          </div>
          <label class="flex flex-col gap-1 text-[11px] text-txtmuted">
            <span>${STATE.lang==='en'?'Top Hook Text on Video':'Заголовок-интрига поверх видео (0–3с)'}</span>
            <input id="hookInp_${Number(c.id)}" type="text" value="${escapeHtml(c.hook_text || '')}" class="inset-box px-3.5 py-2 text-[13px] text-txtprimary font-semibold focus:border-accent focus:ring-0" />
          </label>
          <p class="text-[12px] text-txtmuted leading-relaxed">«${escapeHtml(c.transcript_snippet)}»</p>
          <div class="flex flex-wrap items-center justify-between gap-3 pt-1">
            <div class="flex flex-wrap items-center gap-2 text-[12px] tabular-nums">
              <span class="inset-box px-2.5 py-1">${fmtSecToHMS(c.start_s)} <button data-trim="${Number(c.id)}:-2:0" class="trim-btn ml-1 px-1.5 bg-hoverbg rounded">-2s</button> <button data-trim="${Number(c.id)}:2:0" class="trim-btn px-1.5 bg-hoverbg rounded">+2s</button></span>
              <span class="inset-box px-2.5 py-1">${fmtSecToHMS(c.end_s)} <button data-trim="${Number(c.id)}:0:-2" class="trim-btn ml-1 px-1.5 bg-hoverbg rounded">-2s</button> <button data-trim="${Number(c.id)}:0:2" class="trim-btn px-1.5 bg-hoverbg rounded">+2s</button></span>
              <span class="${c.duration_s > 59.4 ? 'text-critical' : 'text-txtmuted'}">(${Number(c.duration_s)}${durUnit})</span>
            </div>
            <div class="flex flex-wrap items-center gap-2">
              <select id="candPre_${Number(c.id)}" class="bg-inset border border-hairline rounded-full px-2.5 py-1 text-[11px]">${preOpts}</select>
              <select id="candAcc_${Number(c.id)}" class="bg-inset border border-hairline rounded-full px-2.5 py-1 text-[11px]">${accOpts}</select>
              <button data-dismiss="${Number(c.id)}" class="dismiss-btn px-3 py-1.5 rounded-full bg-inset border border-hairline text-txtmuted hover:text-txtprimary text-[12px]">${STATE.lang==='en'?'Dismiss':'Пропустить'}</button>
              <button data-approve-cand="${Number(c.id)}" class="approve-cand-btn px-4 py-1.5 rounded-full bg-accent hover:bg-blue-500 text-white text-[12px] font-medium">${STATE.lang==='en'?'Demo: Queue Slot':'Демо: в очередь'}</button>
            </div>
          </div>
        </div>
      </div>`;
    }).join('') : `<div class="bento-card p-10 text-center text-txtmuted text-[13px]">${STATE.lang==='en'?'No sample highlights left to triage. Live Telegram circles and MP4 uploads remain active!':'Все демо-примеры разобраны. Рабочий сбор ТГ-кружков и загрузка MP4 доступны во вкладке Telegram и в Очереди!'}</div>`;

    document.getElementById('tgChannelsList').innerHTML = tgChans.length ? tgChans.map(s => `
      <div class="inset-box p-4 flex flex-wrap items-center justify-between gap-3">
        <div class="min-w-0 flex-1">
          <div class="text-[14px] font-medium flex items-center gap-2 break-all"><span>${escapeHtml(s.handle_or_url)}</span><span class="shrink-0 px-2 py-0.5 rounded-full bg-success/15 text-success text-[10px]">Live</span></div>
          <div class="text-[12px] text-txtmuted mt-0.5">${escapeHtml(s.distribution_mode)} • Buffer ${Number(s.max_queue_buffer)} • ${Number(s.min_duration_s)}–${Number(s.max_duration_s)}s ${s.target_accounts?.length ? '→ ' + s.target_accounts.map(a=>'@'+escapeHtml(a)).join(', ') : ''}</div>
        </div>
        <div class="flex items-center gap-2 shrink-0">
          <button data-toggle-src="${Number(s.id)}" data-cur="${s.auto_collect_enabled ? 1 : 0}" class="toggle-src-btn px-3 py-1 rounded-full text-[11px] font-medium ${s.auto_collect_enabled ? 'bg-success/15 text-success border border-success/25' : 'bg-hoverbg text-txtmuted border border-hairline'}">${s.auto_collect_enabled ? (STATE.lang==='en'?'Auto-collect ON':'Автосбор ВКЛ') : (STATE.lang==='en'?'Paused':'Пауза')}</button>
          <button data-del-src="${Number(s.id)}" class="del-src-btn px-3 py-1 rounded-full border border-critical/30 text-critical text-[12px]">${STATE.lang==='en'?'Delete':'Удалить'}</button>
        </div>
      </div>`).join('') : `<div class="text-[13px] text-txtmuted py-4">${STATE.lang==='en'?'No Telegram channels connected yet. Click «+ Add TG Channel».':'Пока нет подключённых Telegram-каналов. Нажмите «+ Добавить ТГ-канал» сверху.'}</div>`;
  } catch (e) { showToast(e.message); }
}

document.getElementById('scr-sources').addEventListener('click', async ev => {
  try {
    const delBtn = ev.target.closest('.del-src-btn');
    if (delBtn) {
      delBtn.disabled = true;
      try { await api(`/api/v2/sources/${Number(delBtn.dataset.delSrc)}`, 'DELETE'); showToast(STATE.lang==='en'?'Deleted':'Удалено'); loadSources(); loadOverview(); }
      finally { delBtn.disabled = false; }
      return;
    }
    const togBtn = ev.target.closest('.toggle-src-btn');
    if (togBtn) {
      const next = togBtn.dataset.cur !== '1';
      await api(`/api/v2/sources/${Number(togBtn.dataset.toggleSrc)}`, 'PATCH', { auto_collect_enabled: next });
      return loadSources();
    }
    const trimBtn = ev.target.closest('.trim-btn');
    if (trimBtn) {
      trimBtn.disabled = true;
      const [id, ds, de] = trimBtn.dataset.trim.split(':').map(Number);
      const hook = document.getElementById(`hookInp_${id}`)?.value;
      try { await api(`/api/v2/candidates/${id}/trim`, 'POST', { delta_start: ds, delta_end: de, hook_text: hook }); await loadSources(); }
      finally { trimBtn.disabled = false; }
      return;
    }
    const disBtn = ev.target.closest('.dismiss-btn');
    if (disBtn) { await api(`/api/v2/candidates/${Number(disBtn.dataset.dismiss)}/dismiss`, 'POST'); return loadSources(); }
    const appBtn = ev.target.closest('.approve-cand-btn');
    if (appBtn) {
      appBtn.disabled = true;
      const id = Number(appBtn.dataset.approveCand);
      try {
        const hook = document.getElementById(`hookInp_${id}`)?.value;
        if (hook !== undefined) await api(`/api/v2/candidates/${id}/trim`, 'POST', { hook_text: hook });
        const pre = document.getElementById(`candPre_${id}`)?.value;
        const acc = document.getElementById(`candAcc_${id}`)?.value;
        const r = await api(`/api/v2/candidates/${id}/approve`, 'POST', { preset_key: pre, target_accounts: acc ? [acc] : null });
        showToast(r.message || 'Клип добавлен!');
        loadSources(); loadOverview();
      } finally { appBtn.disabled = false; }
    }
  } catch (e) { showToast(e.message); }
});

async function loadStudio() {
  const seq = ++STATE.reqSeq.studio;
  try {
    const accSel = document.getElementById('studioTestRenderAcc');
    const chosenAcc = accSel.value || 'acc1';
    const [d, as, ban, accRes] = await Promise.all([
      api('/api/v2/presets'),
      api(`/api/v2/assets?account_name=${encodeURIComponent(chosenAcc)}`),
      api('/api/v2/assets/banners'),
      api('/api/v2/accounts'),
    ]);
    if (seq !== STATE.reqSeq.studio) return;
    STATE.presets = d.presets || [];
    STATE.assetsCache = as;

    if (!STATE.presets.some(p => p.preset_key === STATE.activePresetKey) && STATE.presets.length) {
      const defCirc = STATE.presets.find(p => p.layout_mode === 'circle_bg');
      STATE.activePresetKey = (defCirc || STATE.presets[0]).preset_key;
    }

    const activeP = getActivePreset();
    const isCircleMode = (activeP.layout_mode || 'circle_bg') === 'circle_bg';
    const catFiltered = STATE.presets.filter(p => isCircleMode ? p.layout_mode === 'circle_bg' : p.layout_mode !== 'circle_bg');

    document.getElementById('presetTabs').innerHTML = (catFiltered.length ? catFiltered : STATE.presets).map(p => `
      <button data-preset="${escapeHtml(p.preset_key)}" class="preset-tab-btn px-3.5 py-1.5 rounded-full text-[12px] font-medium transition-all ${p.preset_key === STATE.activePresetKey ? 'bg-accent text-white' : 'bg-elevated border border-hairline text-txtmuted hover:text-txtprimary'}">${escapeHtml(p.name)}</button>
    `).join('');

    const isBase = new Set(['gaming_split', 'tg_circles', 'talknet_podcast', 'satisfying_split']).has(STATE.activePresetKey);
    document.getElementById('btnDeletePreset').classList.toggle('hidden', isBase || !STATE.activePresetKey);

    document.getElementById('activeBannerBadge').textContent = ban.is_custom
      ? (STATE.lang==='en' ? `Custom: ${ban.active_name}` : `Свой: ${ban.active_name}`)
      : (STATE.lang==='en' ? `Default: ${ban.active_name}` : `Стандарт: ${ban.active_name}`);
    document.getElementById('phoneBannerImg').src = `/api/preview/banner-frame?timestamp=${STATE.bannerSlideTs}&_=${Date.now()}`;

    const bgs = as.backgrounds || [];
    const firstThumb = bgs[0]?.thumb_url || `/api/preview/background/${encodeURIComponent(chosenAcc)}/bg_beach.mp4`;
    document.getElementById('inpBgAsset').innerHTML =
      `<option value="" data-thumb="${escapeHtml(firstThumb)}">${STATE.lang==='en'?'Random background from folder':'Случайный фон из папки'}</option>` +
      bgs.map(b => `<option value="${escapeHtml(b.filename)}" data-thumb="${escapeHtml(b.thumb_url)}">${escapeHtml(b.filename)}</option>`).join('');

    const mus = as.music || [];
    document.getElementById('inpMusicAsset').innerHTML =
      `<option value="">${STATE.lang==='en'?'Random track from folder':'Случайный трек из папки'}</option>` +
      mus.map(m => `<option value="${escapeHtml(m.filename)}">${escapeHtml(m.filename)}</option>`).join('');

    const sats = (as.satisfying || []).filter(s => s.stream_url);
    document.getElementById('inpSlimeAsset').innerHTML = sats.length
      ? sats.map(s => `<option value="${escapeHtml(s.filename)}" data-stream="${escapeHtml(s.stream_url)}">${escapeHtml(s.display_name)}</option>`).join('')
      : `<option value="" data-stream="">${STATE.lang==='en'?'No samples available':'Нет доступных сэмплов'}</option>`;

    const accList = accRes.accounts || [];
    accSel.innerHTML = accList.length
      ? accList.map(a => `<option value="${escapeHtml(a.account_key)}" ${a.account_key===chosenAcc?'selected':''}>${escapeHtml(a.handle)}</option>`).join('')
      : '<option value="acc1">@acc1</option>';

    applyActivePresetToForm();
    initStudio2DDrag();
  } catch (e) { showToast(e.message); }
}

document.getElementById('presetTabs').addEventListener('click', ev => {
  const b = ev.target.closest('.preset-tab-btn');
  if (b && b.dataset.preset) { STATE.activePresetKey = b.dataset.preset; loadStudio(); }
});

function getActivePreset() { return STATE.presets.find(p => p.preset_key === STATE.activePresetKey) || STATE.presets[0] || {}; }

function switchStudioCategory(cat) {
  const target = STATE.presets.find(p => cat === 'circle' ? p.layout_mode === 'circle_bg' : p.layout_mode !== 'circle_bg');
  if (target) {
    STATE.activePresetKey = target.preset_key;
    loadStudio();
  } else {
    openNewPresetModal();
  }
}

function syncStudioCategoryUI(isCircle) {
  document.getElementById('studioCatCircle').className = `px-4 py-1.5 rounded-full transition-all ${isCircle ? 'bg-accent text-white' : 'text-txtmuted hover:text-txtprimary'}`;
  document.getElementById('studioCatStream').className = `px-4 py-1.5 rounded-full transition-all ${!isCircle ? 'bg-accent text-white' : 'text-txtmuted hover:text-txtprimary'}`;
  document.querySelectorAll('.studio-circle-only').forEach(el => {
    el.classList.toggle('hidden', !isCircle);
  });
  document.querySelectorAll('.studio-stream-only').forEach(el => {
    el.classList.toggle('hidden', isCircle);
  });
  const sb = document.getElementById('studioSyncBadge');
  if (sb) {
    sb.textContent = isCircle
      ? (STATE.lang==='en' ? '● Synced directly to live TG Circle renderer' : '● Настройки Кружков сразу сохраняются в живой рендер')
      : (STATE.lang==='en' ? '🟡 16:9 Slicer Preset Preview (coming with auto-clipping server)' : '🟡 Конструктор под сервер авто-нарезки 16:9');
    sb.className = isCircle
      ? 'self-start px-3 py-1 rounded-full bg-success/15 border border-success/30 text-success text-[11px]'
      : 'self-start px-3 py-1 rounded-full bg-warning/15 border border-warning/30 text-warning text-[11px]';
  }
}

function syncHookPair(srcEl) {
  const checked = Boolean(srcEl.checked);
  const h1 = document.getElementById('inpHookOn');
  const h2 = document.getElementById('inpHookOnStream');
  if (h1) h1.checked = checked;
  if (h2) h2.checked = checked;
  syncStudioPreview();
}

function applyActivePresetToForm() {
  const p = getActivePreset();
  const isCircleMode = (p.layout_mode || 'circle_bg') === 'circle_bg';
  syncStudioCategoryUI(isCircleMode);

  document.getElementById('activePresetName').textContent = p.name || p.preset_key || '—';
  document.getElementById('inpPresetName').value = p.name || '';
  document.getElementById('inpMirror').checked = Boolean(p.mirror_circle);
  document.getElementById('inpShadow').checked = p.circle_shadow !== 0 && p.circle_shadow !== false;
  document.getElementById('inpSubsOn').checked = Boolean(p.subtitles_enabled);
  const hookOn = Boolean(p.hook_enabled);
  document.getElementById('inpHookOn').checked = hookOn;
  document.getElementById('inpHookOnStream').checked = hookOn;
  document.getElementById('inpHookMode').value = p.hook_mode || 'ai_auto';

  document.getElementById('inpBannerY').value = p.banner_y ?? 0;
  document.getElementById('inpBannerScale').value = p.banner_scale ?? 1.0;
  document.getElementById('inpBannerX').value = p.banner_x_offset ?? 0;
  document.getElementById('inpCircleSize').value = p.circle_size ?? 950;
  document.getElementById('inpCircleY').value = p.circle_y ?? 730;
  document.getElementById('inpCircleX').value = p.circle_x_offset ?? 0;
  document.getElementById('inpCornerRadius').value = p.corner_radius ?? 120;
  document.getElementById('inpBorderPx').value = p.circle_border_px ?? 0;

  document.getElementById('inpBgDim').value = p.bg_dim ?? 0.15;
  document.getElementById('inpBgBlur').value = p.bg_blur ?? 1;
  document.getElementById('inpMusicMode').value = p.music_mode || 'auto';
  document.getElementById('inpMusicVol').value = p.music_volume ?? 0.25;
  document.getElementById('inpDucking').value = p.ducking_strength || 'x4';
  document.getElementById('inpEndFade').value = p.end_fade_s ?? 0.4;
  document.getElementById('inpUniquify').checked = Boolean(p.uniquify_enabled);
  document.getElementById('inpCrf').value = String(p.crf_quality || 22);
  document.getElementById('inpMaxDur').value = p.max_duration_s || 59.4;

  const subSt = p.subtitle_style || {};
  document.getElementById('inpHiColor').value = subSt.highlight || '#FF9F0A';
  if (subSt.font) document.getElementById('inpSubFont').value = subSt.font;
  if (subSt.words_per_line) document.getElementById('inpSubWords').value = subSt.words_per_line;

  const bgSel = document.getElementById('inpBgAsset');
  bgSel.value = (p.bg_asset && Array.from(bgSel.options).some(o => o.value === p.bg_asset)) ? p.bg_asset : '';
  const musSel = document.getElementById('inpMusicAsset');
  musSel.value = (p.music_asset && Array.from(musSel.options).some(o => o.value === p.music_asset)) ? p.music_asset : '';
  const slSel = document.getElementById('inpSlimeAsset');
  if (p.slime_asset && Array.from(slSel.options).some(o => o.value === p.slime_asset)) slSel.value = p.slime_asset;

  const cc = p.crop_coords || {};
  const camPct = Math.round((cc.h && Number(cc.h) > 0.15 && Number(cc.h) <= 0.6) ? Number(cc.h) * 100 : 40);
  document.getElementById('inpCamRatio').value = Math.min(50, Math.max(25, camPct));

  document.querySelectorAll('.lmode-tile').forEach(btn => {
    const sel = btn.dataset.lmode === (p.layout_mode || 'gaming_split');
    btn.className = `lmode-tile inset-box p-3.5 text-left transition-all flex flex-col justify-between gap-1.5 ${sel ? 'border-accent ring-1 ring-accent bg-accent/10' : 'hover:bg-hoverbg'}`;
  });
  setWindowShape(p.shape || 'circle', false);
  setStudioPreviewSource(isCircleMode ? 'circle' : 'stream', false);
  syncStudioPreview();
}

function setLayoutMode(mode) {
  const p = getActivePreset();
  p.layout_mode = mode;
  document.querySelectorAll('.lmode-tile').forEach(btn => {
    const sel = btn.dataset.lmode === mode;
    btn.className = `lmode-tile inset-box p-3.5 text-left transition-all flex flex-col justify-between gap-1.5 ${sel ? 'border-accent ring-1 ring-accent bg-accent/10' : 'hover:bg-hoverbg'}`;
  });
  syncStudioCategoryUI(mode === 'circle_bg');
  setStudioPreviewSource(mode === 'circle_bg' ? 'circle' : 'stream', false);
  syncStudioPreview();
}
function setWindowShape(shp, refresh = true) {
  const p = getActivePreset(); p.shape = shp;
  document.getElementById('shpCircle').className = `px-2.5 py-0.5 rounded-full ${shp === 'circle' ? 'bg-accent text-white' : 'text-txtmuted'}`;
  document.getElementById('shpSquare').className = `px-2.5 py-0.5 rounded-full ${shp !== 'circle' ? 'bg-accent text-white' : 'text-txtmuted'}`;
  document.getElementById('cornerRadiusBox').classList.toggle('hidden', shp === 'circle');
  if (refresh) syncStudioPreview();
}
function setStudioPreviewSource(src, refresh = true) {
  STATE.previewSource = src;
  if (refresh) syncStudioPreview();
}
function resetCenterAxis(which) {
  if (which === 'circle') document.getElementById('inpCircleX').value = 0;
  else document.getElementById('inpBannerX').value = 0;
  syncStudioPreview();
}
function setBannerPreviewSlide(ts, btn) {
  STATE.bannerSlideTs = ts;
  document.querySelectorAll('.ban-slide-btn').forEach(b => {
    b.className = 'ban-slide-btn px-2.5 py-0.5 rounded-full ' + (b === btn ? 'bg-hoverbg text-txtprimary' : 'text-txtmuted');
  });
  document.getElementById('phoneBannerImg').src = `/api/preview/banner-frame?timestamp=${ts}&_=${Date.now()}`;
}
function renderSafeZonesBtn() {
  const b = document.getElementById('btnSafeZones');
  b.textContent = STATE.safeZones ? t('sz_on') : t('sz_off');
  b.className = STATE.safeZones
    ? 'px-3 py-1.5 rounded-full bg-success/10 border border-success/30 text-success text-[11px] font-medium'
    : 'px-3 py-1.5 rounded-full bg-inset border border-hairline text-txtmuted text-[11px] font-medium';
}
function toggleSafeZones() { STATE.safeZones = !STATE.safeZones; document.getElementById('phoneSafeZones').classList.toggle('hidden', !STATE.safeZones); renderSafeZonesBtn(); }

function syncStudioPreview() {
  const p = getActivePreset();
  const mode = p.layout_mode || 'circle_bg';
  const showCircle = mode === 'circle_bg';
  const studioActive = STATE.screen === 'studio';
  const pxScale = 300 / 1080;

  document.getElementById('phoneGamingView').classList.toggle('hidden', showCircle || mode !== 'gaming_split');
  document.getElementById('phoneTalknetView').classList.toggle('hidden', showCircle || mode !== 'talknet_crop');
  document.getElementById('phoneSlimeView').classList.toggle('hidden', showCircle || mode !== 'slime_split');
  document.getElementById('phoneCirclePreview').classList.toggle('hidden', !showCircle);
  document.getElementById('streamSourceDiagram').classList.toggle('hidden', showCircle);

  document.getElementById('streamCamHeightRow').classList.toggle('hidden', mode !== 'gaming_split');
  document.getElementById('streamSlimePickRow').classList.toggle('hidden', mode !== 'slime_split');

  // Stream diagram & webcam split percentage
  if (!showCircle) {
    const camRatio = parseInt(document.getElementById('inpCamRatio').value || '40', 10);
    document.getElementById('valCamRatio').textContent = `${camRatio}%`;
    document.getElementById('phoneGamingCamSlot').style.height = `${camRatio}%`;
    const diagImg = document.getElementById('streamDiagramImg');
    const isPod = mode === 'talknet_crop';
    diagImg.src = isPod ? '/api/v2/assets/sample-frame/sample_podcast_16x9.jpg' : '/api/v2/assets/sample-frame/sample_stream_16x9.jpg';
    document.getElementById('diagCamBox').classList.toggle('hidden', mode !== 'gaming_split');
    const dgBox = document.getElementById('diagGameBox');
    const dgLbl = document.getElementById('diagGameLbl');
    dgBox.classList.remove('hidden');
    if (mode === 'talknet_crop') {
      dgBox.style.left = '12%'; dgBox.style.right = '56%';
      dgLbl.textContent = STATE.lang === 'en' ? 'Auto-Focus 9:16' : 'Авто-фокус 9:16';
    } else if (mode === 'slime_split') {
      dgBox.style.left = '22%'; dgBox.style.right = '22%';
      dgLbl.textContent = STATE.lang === 'en' ? 'Top 54% Clip' : 'Верхние 54% кадра';
    } else {
      dgBox.style.left = '28%'; dgBox.style.right = '28%';
      dgLbl.textContent = t('diag_game');
    }
  }

  // Exact proportional positioning for Circle + Alpha Banner on 300x533 (scaled 1080x1920)
  const banY = parseInt(document.getElementById('inpBannerY').value || '0', 10);
  const banScale = parseFloat(document.getElementById('inpBannerScale').value || '1.0');
  const banX = parseInt(document.getElementById('inpBannerX').value || '0', 10);
  const cSize = parseInt(document.getElementById('inpCircleSize').value || '950', 10);
  const cY = parseInt(document.getElementById('inpCircleY').value || '730', 10);
  const cX = parseInt(document.getElementById('inpCircleX').value || '0', 10);
  const cRad = parseInt(document.getElementById('inpCornerRadius').value || '120', 10);
  const cBorder = parseInt(document.getElementById('inpBorderPx').value || '0', 10);
  const cShadow = document.getElementById('inpShadow').checked;
  const mirror = document.getElementById('inpMirror').checked;
  const dim = parseFloat(document.getElementById('inpBgDim').value || '0.15');
  const blur = parseInt(document.getElementById('inpBgBlur').value || '1', 10);
  const musVol = parseFloat(document.getElementById('inpMusicVol').value || '0.25');
  const fadeS = parseFloat(document.getElementById('inpEndFade').value || '0.4');

  // Update readouts
  document.getElementById('valBannerY').textContent = `${banY}px`;
  document.getElementById('valBannerScale').textContent = `${banScale.toFixed(2)}x`;
  document.getElementById('valBannerX').textContent = `${banX}px`;
  document.getElementById('valCircleSize').textContent = `${cSize}px`;
  document.getElementById('valCircleY').textContent = `${cY}px`;
  document.getElementById('valCircleX').textContent = `${cX}px`;
  document.getElementById('valCornerRad').textContent = `${cRad}px`;
  document.getElementById('valBorderPx').textContent = `${cBorder}px`;
  document.getElementById('valBgDim').textContent = dim.toFixed(2);
  document.getElementById('valBgBlur').textContent = `${blur}px`;
  document.getElementById('valMusVol').textContent = `${Math.round(musVol * 100)}%`;
  document.getElementById('valFadeS').textContent = `${fadeS.toFixed(1)}s`;

  // Apply Banner canvas geometry
  const bWrap = document.getElementById('phoneBannerWrap');
  bWrap.style.top = `${banY * pxScale}px`;
  bWrap.style.width = `${300 * banScale}px`;
  bWrap.style.left = `calc(50% + ${banX * pxScale}px)`;
  bWrap.style.transform = 'translateX(-50%)';

  // Apply Circle canvas geometry
  const cWin = document.getElementById('phoneCircleWin');
  const cShEl = document.getElementById('phoneCircleShadow');
  const cScaled = cSize * pxScale;
  const isCircleShape = (p.shape || 'circle') === 'circle';
  const brStr = isCircleShape ? '9999px' : `${cRad * pxScale}px`;
  cWin.style.width = `${cScaled}px`;
  cWin.style.height = `${cScaled}px`;
  cWin.style.top = `${cY * pxScale}px`;
  cWin.style.left = `calc(50% + ${cX * pxScale}px)`;
  cWin.style.transform = 'translateX(-50%)';
  cWin.style.borderRadius = brStr;
  cWin.style.border = cBorder > 0 ? `${Math.max(1, cBorder * pxScale)}px solid rgba(255,255,255,0.9)` : 'none';
  document.getElementById('phoneCircleVideo').style.transform = mirror ? 'scaleX(-1)' : '';

  if (cShadow) {
    cShEl.style.display = 'block';
    cShEl.style.width = `${cScaled}px`;
    cShEl.style.height = `${cScaled}px`;
    cShEl.style.top = `${cY * pxScale + 3}px`;
    cShEl.style.left = `calc(50% + ${cX * pxScale}px)`;
    cShEl.style.transform = 'translateX(-50%)';
    cShEl.style.borderRadius = brStr;
    cShEl.style.boxShadow = '0 10px 24px rgba(0,0,0,0.85)';
  } else {
    cShEl.style.display = 'none';
  }

  // Background thumbnail + single brightness/blur matching FFmpeg (visible in Circle Mode)
  const bgImg = document.getElementById('phoneBgImg');
  if (showCircle) {
    const bgSel = document.getElementById('inpBgAsset');
    const bgThumb = bgSel?.options[bgSel.selectedIndex]?.dataset?.thumb;
    if (bgThumb && bgImg.getAttribute('src') !== bgThumb) {
      bgImg.src = bgThumb;
    } else if (bgImg.complete && bgImg.naturalWidth > 0) {
      bgImg.classList.remove('hidden');
    }
    bgImg.style.filter = `brightness(${Math.max(0.15, 1 - dim)}) blur(${blur > 0 ? Math.max(0.6, blur * pxScale).toFixed(1) : 0}px)`;
  } else {
    bgImg.classList.add('hidden');
  }

  const circleVid = document.getElementById('phoneCircleVideo');
  if (studioActive && showCircle) {
    if (!circleVid.getAttribute('src')) circleVid.src = '/api/v2/assets/sample-circle';
    circleVid.play().catch(()=>{});
  } else {
    circleVid.pause();
  }

  const slimeSel = document.getElementById('inpSlimeAsset');
  const slimeUrl = slimeSel?.options[slimeSel.selectedIndex]?.dataset?.stream;
  const slimeVid = document.getElementById('phoneSlimeVideo');
  if (studioActive && !showCircle && mode === 'slime_split' && slimeUrl) {
    if (slimeVid.getAttribute('src') !== slimeUrl) slimeVid.src = slimeUrl;
    slimeVid.play().catch(()=>{});
    document.getElementById('phoneBottomLabel').textContent = '🍭 ' + (slimeSel.options[slimeSel.selectedIndex]?.text || 'Залипалка 9:16');
  } else {
    slimeVid.pause();
  }

  const hookChk = showCircle ? document.getElementById('inpHookOn').checked : document.getElementById('inpHookOnStream').checked;
  const hookEl = document.getElementById('phoneHookBadge');
  hookEl.classList.toggle('hidden', !hookChk);
  hookEl.style.top = showCircle ? `${Math.max(40, cY - 145) * pxScale}px` : '40px';
  document.getElementById('phoneCaptions').classList.toggle('hidden', showCircle || !document.getElementById('inpSubsOn').checked);
  document.getElementById('phoneCapHi').style.color = document.getElementById('inpHiColor').value;

  const explainMapRu = {
    gaming_split: 'Как работает 16:9 → 9:16: вебка вырезается в верхнюю зону, широкая игра обрезается по центру снизу.',
    talknet_crop: 'Авто-фокус 9:16: ИИ наводит вертикальную рамку прямо на активного говорящего человека.',
    circle_bg: 'Тяните кружок и баннер прямо мышкой внутри экрана! Настройки 1 в 1 соответствуют рендеру 1080×1920.',
    slime_split: 'Сплит 9:16: сверху основное видео 16:9, снизу выбранный ролик-залипалка из Ассетов.'
  };
  const explainMapEn = {
    gaming_split: '16:9 → 9:16: webcam crops into top box while 16:9 gameplay fills the lower area.',
    talknet_crop: 'Auto-Focus 9:16: AI pans the vertical crop onto the active speaker smoothly.',
    circle_bg: 'Drag the circle & banner directly on the phone preview! All coordinates match 1080×1920 FFmpeg output.',
    slime_split: 'Satisfying Split: top 16:9 clip + bottom loop from Assets.'
  };
  document.getElementById('phoneModeExplain').textContent = (STATE.lang === 'en' ? explainMapEn : explainMapRu)[mode] || '';
}

function initStudio2DDrag() {
  if (STATE.dragBound) return;
  STATE.dragBound = true;
  const pxScale = 300 / 1080;
  const guide = document.getElementById('phoneCenterGuide');

  const bindEl = (el, kind) => {
    el.addEventListener('pointerdown', ev => {
      if (ev.pointerType === 'mouse' && ev.button !== 0) return;
      ev.preventDefault();
      ev.stopPropagation();
      const pid = ev.pointerId;
      try { el.setPointerCapture(pid); } catch (e) {}
      const startX = ev.clientX, startY = ev.clientY;
      const baseX = parseInt(document.getElementById(kind === 'circle' ? 'inpCircleX' : 'inpBannerX').value || '0', 10);
      const baseY = parseInt(document.getElementById(kind === 'circle' ? 'inpCircleY' : 'inpBannerY').value || '0', 10);

      const onMove = mv => {
        if (mv.pointerId !== pid) return;
        const dyPx = Math.round((mv.clientY - startY) / pxScale);
        const dxPx = Math.round((mv.clientX - startX) / pxScale);
        const minY = kind === 'circle' ? 400 : 0;
        const maxY = kind === 'circle' ? 1000 : 400;
        const nextY = Math.max(minY, Math.min(maxY, baseY + dyPx));
        let nextX = Math.max(-250, Math.min(250, baseX + dxPx));
        const snapped = Math.abs(nextX) <= 12;
        if (snapped) nextX = 0;
        guide.classList.toggle('hidden', !snapped);
        document.getElementById(kind === 'circle' ? 'inpCircleY' : 'inpBannerY').value = nextY;
        document.getElementById(kind === 'circle' ? 'inpCircleX' : 'inpBannerX').value = nextX;
        syncStudioPreview();
      };
      const onUp = up => {
        if (up.pointerId !== pid) return;
        guide.classList.add('hidden');
        try { el.releasePointerCapture(pid); } catch (e) {}
        el.removeEventListener('pointermove', onMove);
        el.removeEventListener('pointerup', onUp);
        el.removeEventListener('pointercancel', onUp);
      };
      el.addEventListener('pointermove', onMove);
      el.addEventListener('pointerup', onUp);
      el.addEventListener('pointercancel', onUp);
    });
  };
  bindEl(document.getElementById('phoneCircleWin'), 'circle');
  bindEl(document.getElementById('phoneBannerWrap'), 'banner');
}

function collectPresetFormPayload(customName = null) {
  const p = getActivePreset();
  const clampedDur = Math.min(180, Math.max(10, parseFloat(document.getElementById('inpMaxDur').value || '59.4')));
  const isCircle = (p.layout_mode || 'circle_bg') === 'circle_bg';
  const camRatio = parseInt(document.getElementById('inpCamRatio').value || '40', 10) / 100.0;
  return {
    name: customName || document.getElementById('inpPresetName').value.trim() || p.name || p.preset_key,
    layout_mode: p.layout_mode || 'circle_bg',
    shape: p.shape || 'circle',
    corner_radius: parseInt(document.getElementById('inpCornerRadius').value || '120', 10),
    circle_border_px: parseInt(document.getElementById('inpBorderPx').value || '0', 10),
    circle_shadow: document.getElementById('inpShadow').checked,
    mirror_circle: document.getElementById('inpMirror').checked,
    circle_size: parseInt(document.getElementById('inpCircleSize').value || '950', 10),
    circle_y: parseInt(document.getElementById('inpCircleY').value || '730', 10),
    circle_x_offset: parseInt(document.getElementById('inpCircleX').value || '0', 10),
    banner_y: parseInt(document.getElementById('inpBannerY').value || '0', 10),
    banner_scale: parseFloat(document.getElementById('inpBannerScale').value || '1.0'),
    banner_x_offset: parseInt(document.getElementById('inpBannerX').value || '0', 10),
    bg_asset: document.getElementById('inpBgAsset').value || '',
    slime_asset: document.getElementById('inpSlimeAsset').value || '',
    music_asset: document.getElementById('inpMusicAsset').value || '',
    bg_dim: parseFloat(document.getElementById('inpBgDim').value || '0.15'),
    bg_blur: parseInt(document.getElementById('inpBgBlur').value || '1', 10),
    music_mode: document.getElementById('inpMusicMode').value,
    music_volume: parseFloat(document.getElementById('inpMusicVol').value || '0.25'),
    ducking_strength: document.getElementById('inpDucking').value,
    end_fade_s: parseFloat(document.getElementById('inpEndFade').value || '0.4'),
    crop_coords: { x: 0.5, y: 0.18, w: 0.32, h: camRatio },
    subtitles_enabled: document.getElementById('inpSubsOn').checked,
    subtitle_style: {
      font: document.getElementById('inpSubFont').value || 'Inter Black',
      highlight: document.getElementById('inpHiColor').value || '#FF9F0A',
      words_per_line: document.getElementById('inpSubWords').value || '1-3'
    },
    hook_enabled: isCircle ? document.getElementById('inpHookOn').checked : document.getElementById('inpHookOnStream').checked,
    hook_mode: document.getElementById('inpHookMode').value,
    uniquify_enabled: document.getElementById('inpUniquify').checked,
    crf_quality: parseInt(document.getElementById('inpCrf').value || '22', 10),
    max_duration_s: clampedDur,
  };
}

async function saveActivePreset() {
  const p = getActivePreset();
  if (!p.preset_key) return;
  try {
    await api(`/api/v2/presets/${encodeURIComponent(p.preset_key)}`, 'POST', collectPresetFormPayload());
    showToast(STATE.lang==='en'?'Saved and synced to live renderer!':'Сохранено и применено к рендеру!'); loadStudio();
  } catch (e) { showToast(e.message); }
}

async function deleteActivePreset() {
  const p = getActivePreset();
  if (!p.preset_key) return;
  const wasCircle = (p.layout_mode || 'circle_bg') === 'circle_bg';
  try {
    await api(`/api/v2/presets/${encodeURIComponent(p.preset_key)}`, 'DELETE');
    const fallback = STATE.presets.find(x => x.preset_key !== p.preset_key && (wasCircle ? x.layout_mode === 'circle_bg' : x.layout_mode !== 'circle_bg'));
    STATE.activePresetKey = (fallback && fallback.preset_key) || (wasCircle ? 'tg_circles' : 'gaming_split');
    showToast(STATE.lang==='en'?'Preset deleted':'Шаблон удалён'); loadStudio();
  } catch (e) { showToast(e.message); }
}

async function cloneActivePreset() {
  const p = getActivePreset();
  if (!p.preset_key) return;
  try {
    const newKey = `${p.preset_key.slice(0,32)}_copy_${Math.floor(Date.now()/100)%10000}`;
    await api(`/api/v2/presets/${encodeURIComponent(newKey)}`, 'POST', collectPresetFormPayload(`${p.name} (Копия)`));
    STATE.activePresetKey = newKey;
    showToast(STATE.lang==='en'?'Preset cloned!':'Шаблон клонирован!'); loadStudio();
  } catch (e) { showToast(e.message); }
}

async function uploadCustomBanner(inp) {
  if (!inp.files || !inp.files[0]) return;
  const fd = new FormData(); fd.append('file', inp.files[0]);
  try {
    showToast(STATE.lang==='en'?'Uploading banner...':'Загружаем баннер...');
    await api('/api/v2/assets/banner/upload', 'POST', fd);
    document.getElementById('phoneBannerImg').src = `/api/preview/banner-frame?timestamp=${STATE.bannerSlideTs}&_=${Date.now()}`;
    showToast(STATE.lang==='en'?'Custom banner updated!':'Свой баннер установлен!');
    loadStudio();
  } catch (e) { showToast(e.message); }
  finally { inp.value = ''; }
}

async function resetCustomBanner() {
  try {
    await api('/api/v2/assets/banner/reset', 'POST');
    document.getElementById('phoneBannerImg').src = `/api/preview/banner-frame?timestamp=${STATE.bannerSlideTs}&_=${Date.now()}`;
    showToast(STATE.lang==='en'?'Default banner restored':'Стандартный баннер восстановлен');
    loadStudio();
  } catch (e) { showToast(e.message); }
}

async function uploadTestCirclePreview(inp) {
  if (!inp.files || !inp.files[0]) return;
  const fd = new FormData(); fd.append('file', inp.files[0]);
  try {
    await api('/api/assets/preview-circle/upload', 'POST', fd);
    const v = document.getElementById('phoneCircleVideo');
    v.poster = `/api/preview/circle-frame?t=${Date.now()}`;
    v.src = `/api/v2/assets/sample-circle?t=${Date.now()}`;
    v.play().catch(()=>{});
    showToast(STATE.lang==='en'?'Test circle updated':'Тестовый кружок обновлён');
  } catch (e) { showToast(e.message); }
  finally { inp.value = ''; }
}

async function resetTestCirclePreview() {
  try {
    await api('/api/assets/preview-circle', 'DELETE');
    const v = document.getElementById('phoneCircleVideo');
    v.poster = `/api/preview/circle-frame?t=${Date.now()}`;
    v.src = `/api/v2/assets/sample-circle?t=${Date.now()}`;
    v.play().catch(()=>{});
    showToast(STATE.lang==='en'?'Default circle restored':'Стандартный кружок восстановлен');
  } catch (e) { showToast(e.message); }
}

async function runRealTestRender() {
  const btn = document.getElementById('btnRealTestRender');
  const p = getActivePreset();
  const acc = document.getElementById('studioTestRenderAcc').value || 'acc1';
  btn.disabled = true;
  try {
    if (p.preset_key) {
      await api(`/api/v2/presets/${encodeURIComponent(p.preset_key)}`, 'POST', collectPresetFormPayload());
    }
    showToast(STATE.lang==='en'?'Rendering 15s test clip...':'Рендерим реальный 15с ролик по текущим настройкам...');
    const r = await api(`/api/v2/studio/test-render?account=${encodeURIComponent(acc)}&preset_key=${encodeURIComponent(p.preset_key || 'tg_circles')}`, 'POST');
    if (r.video_url) openVideoModal('Реальный тест-рендер 9:16', r.video_url);
    else showToast('Тест-рендер завершён');
  } catch (e) { showToast(e.message); }
  finally { btn.disabled = false; }
}

function openNewPresetModal() { document.getElementById('preModalName').value = ''; document.getElementById('presetModal').classList.remove('hidden'); }
async function submitNewPreset() {
  const name = document.getElementById('preModalName').value.trim();
  if (!name) return showToast('Введите название');
  const key = 'preset_' + Math.floor(Date.now()/100);
  try {
    await api(`/api/v2/presets/${key}`, 'POST', collectPresetFormPayload(name));
    closeModal('presetModal');
    STATE.activePresetKey = key;
    loadStudio(); showToast(STATE.lang==='en'?'Preset created':'Шаблон создан');
  } catch (e) { showToast(e.message); }
}

function syncQueueTabUI(tb) {
  STATE.queueTab = tb;
  document.querySelectorAll('.qt-btn').forEach(b => {
    const a = b.dataset.qt === tb;
    b.className = `qt-btn py-2.5 whitespace-nowrap border-b-2 text-[13px] font-medium ${a ? 'border-accent text-txtprimary' : 'border-transparent text-txtmuted'}`;
  });
}
function setQueuePlatform(p) {
  STATE.queuePlatform = p;
  STATE.selectedQueueIds.clear();
  document.querySelectorAll('.qp-btn').forEach(b => {
    const a = b.dataset.qp === p;
    b.className = `qp-btn px-3.5 py-1.5 rounded-full text-[12px] font-medium ${a ? 'bg-white text-black' : 'bg-elevated border border-hairline text-txtmuted'}`;
  });
  loadQueue();
}
function setQueueTab(tb) {
  STATE.selectedQueueIds.clear();
  syncQueueTabUI(tb);
  loadQueue();
}
function onQueueAccountChange() {
  STATE.selectedQueueIds.clear();
  loadQueue();
}
function setQueueView(v) {
  STATE.queueView = v;
  document.getElementById('qvList').className = `px-3 py-1 rounded-full ${v === 'list' ? 'bg-hoverbg text-txtprimary' : 'text-txtmuted'}`;
  document.getElementById('qvCal').className = `px-3 py-1 rounded-full ${v === 'calendar' ? 'bg-hoverbg text-txtprimary' : 'text-txtmuted'}`;
  // Immediately reflect toggle in DOM while fresh calendar/list data loads
  document.getElementById('queueListContainer').classList.toggle('hidden', v === 'calendar');
  document.getElementById('queueCalendarWrap').classList.toggle('hidden', v !== 'calendar');
  document.getElementById('queueTabsRow').classList.toggle('opacity-50', v === 'calendar');
  loadQueue();
}

async function copyCaptionText(txt) {
  if (!txt) return;
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(txt);
      return showToast(STATE.lang==='en'?'Caption copied':'Подпись скопирована');
    }
    const ta = document.createElement('textarea');
    ta.value = txt; ta.style.position = 'fixed'; ta.style.opacity = '0';
    document.body.appendChild(ta); ta.select();
    const ok = document.execCommand('copy');
    ta.remove();
    showToast(ok ? (STATE.lang==='en'?'Caption copied':'Подпись скопирована') : 'Не удалось скопировать');
  } catch (e) { showToast('Не удалось скопировать'); }
}

async function loadQueue() {
  const seq = ++STATE.reqSeq.queue;
  try {
    const sel = document.getElementById('qAccountFilter');
    const acc = sel.value || 'all';
    const isCal = STATE.queueView === 'calendar';
    document.getElementById('queueTabsRow').classList.toggle('opacity-50', isCal);

    let dMeta = null;
    if (!isCal) {
      dMeta = await api(`/api/v2/queue?platform=${encodeURIComponent(STATE.queuePlatform)}&account=${encodeURIComponent(acc)}&limit=1`);
      if (seq !== STATE.reqSeq.queue) return;
      const cPre = dMeta.counts || {};
      if (!STATE.queueTab || ((cPre[STATE.queueTab] || 0) === 0 && STATE._autoPickQueue !== false)) {
        const order = ['needs_review', 'manual_ready', 'scheduled', 'failed', 'posted'];
        const picked = order.find(k => (cPre[k] || 0) > 0) || 'needs_review';
        syncQueueTabUI(picked);
      }
      STATE._autoPickQueue = false;
    }

    const qUrl = isCal
      ? `/api/v2/queue?platform=${encodeURIComponent(STATE.queuePlatform)}&account=${encodeURIComponent(acc)}&bucket=calendar&limit=350`
      : `/api/v2/queue?platform=${encodeURIComponent(STATE.queuePlatform)}&account=${encodeURIComponent(acc)}&bucket=${encodeURIComponent(STATE.queueTab)}&limit=150`;

    const [d, accRes] = await Promise.all([api(qUrl), api('/api/v2/accounts')]);
    if (seq !== STATE.reqSeq.queue) return;

    const metaSrc = dMeta || d;
    const c = metaSrc.counts || {};
    for (const k of ['needs_review', 'scheduled', 'manual_ready', 'posted', 'failed']) {
      const el = document.getElementById(`qc_${k}`); if (el) el.textContent = c[k] || 0;
    }
    const pc = metaSrc.platform_counts || {};
    const pNames = { all: (STATE.lang==='en'?'All':'Все'), instagram: 'Instagram', youtube: 'YouTube', vk: 'VK', tiktok: 'TikTok', manual_tg: (STATE.lang==='en'?'Manual TG':'Ручной ТГ') };
    document.querySelectorAll('.qp-btn').forEach(b => {
      const pk = b.dataset.qp;
      b.textContent = `${pNames[pk] || pk} (${pc[pk] || 0})`;
    });

    const curVal = sel.value || 'all';
    const opts = '<option value="all">' + (STATE.lang==='en'?'All Accounts':'Все аккаунты') + '</option>' + (accRes.accounts || []).map(a => `<option value="${escapeHtml(a.account_key)}">${escapeHtml(a.handle)} (${escapeHtml(a.platform)})</option>`).join('');
    sel.innerHTML = opts;
    sel.value = Array.from(sel.options).some(o => o.value === curVal) ? curVal : 'all';

    const listEl = document.getElementById('queueListContainer');
    const calWrap = document.getElementById('queueCalendarWrap');
    const calEl = document.getElementById('queueCalendarContainer');
    const unschedEl = document.getElementById('calUnscheduledStrip');
    const items = d.videos || [];
    STATE.queueItems = items;
    const durUnit = STATE.lang === 'en' ? 's' : 'с';

    if (isCal) {
      listEl.classList.add('hidden');
      calWrap.classList.remove('hidden');
      document.getElementById('bulkApproveBtn').classList.add('hidden');

      const datedItems = items.filter(v => v.scheduled_weekday !== null && v.scheduled_weekday !== undefined && v.scheduled_weekday >= 0 && v.scheduled_weekday < 7);
      const unscheduled = items.filter(v => v.scheduled_weekday === -1 || v.scheduled_weekday == null);
      const statsEl = document.getElementById('calStatsPill');
      if (statsEl) {
        statsEl.textContent = STATE.lang === 'en'
          ? `Scheduled/Posted: ${datedItems.length} • Awaiting slot: ${unscheduled.length}`
          : `По дням недели: ${datedItems.length} • Без даты (в очереди): ${unscheduled.length}`;
      }

      if (unscheduled.length > 0) {
        unschedEl.classList.remove('hidden');
        unschedEl.innerHTML = `
          <div class="flex items-center justify-between text-[12px]">
            <span class="font-semibold text-warning">${STATE.lang==='en'?'⏳ In Queue Without Fixed Time':'⏳ В очереди без времени (ожидают слота или ручной отправки)'} (${unscheduled.length})</span>
            <button onclick="setQueueView('list')" class="text-accent hover:underline text-[11px]">${STATE.lang==='en'?'Open List →':'Открыть списком →'}</button>
          </div>
          <div class="flex flex-wrap gap-2">
            ${unscheduled.slice(0, 12).map(v => `
              <button ${v.has_playable ? `data-calplay="${Number(v.id)}" data-qurl="${escapeHtml(v.stream_url)}"` : ''} class="cal-play-btn inset-box px-3 py-2 flex items-center gap-2 text-[11px] max-w-[230px] text-left hover:bg-hoverbg">
                <span class="px-1.5 py-0.5 rounded bg-accent/15 text-accent shrink-0">${escapeHtml((t('st_labels')[v.status]) || v.status)}</span>
                <span class="font-medium truncate">@${escapeHtml(v.account_name || 'acc1')}</span>
                <span class="text-txtmuted tabular-nums shrink-0">${v.duration ? Math.round(v.duration)+durUnit : ''}</span>
              </button>
            `).join('')}
            ${unscheduled.length > 12 ? `<span class="text-[11px] text-txtmuted self-center">+${unscheduled.length - 12}</span>` : ''}
          </div>`;
      } else {
        unschedEl.classList.add('hidden');
      }

      const weekDays = (t('days') || []).slice(0, 7);
      calEl.innerHTML = weekDays.map((day, idx) => {
        const colItems = items.filter(v => v.scheduled_weekday === idx);
        return `<div class="bento-card p-3 flex flex-col gap-2 min-h-[200px]">
          <div class="flex items-center justify-between text-[12px] font-semibold border-b border-hairline pb-1.5">
            <span class="text-txtprimary">${escapeHtml(day)}</span>
            <span class="px-1.5 py-0.5 rounded-full bg-inset text-txtmuted tabular-nums text-[10px]">${colItems.length}</span>
          </div>
          ${colItems.slice(0, 8).map(v => `
            <button ${v.has_playable ? `data-calplay="${Number(v.id)}" data-qurl="${escapeHtml(v.stream_url)}"` : ''} class="cal-play-btn w-full text-left inset-box p-2 text-[11px] flex flex-col gap-1 border-l-2 hover:bg-hoverbg ${v.status==='POSTED'?'border-l-success':(v.status==='FAILED'?'border-l-critical':'border-l-accent')}">
              <div class="flex items-center justify-between gap-1">
                <span class="font-semibold truncate">@${escapeHtml(v.account_name || 'acc1')}</span>
                <span class="text-[10px] text-txtmuted shrink-0 tabular-nums">${escapeHtml(v.scheduled_human || '')}</span>
              </div>
              <div class="text-[10px] text-txtmuted truncate">${escapeHtml((t('st_labels')[v.status]) || v.status)} • ${escapeHtml(v.platform)}</div>
            </button>`).join('') || `<div class="text-[11px] text-txtmuted/60 mt-6 text-center">${STATE.lang==='en'?'No posts':'Нет постов'}</div>`}
          ${colItems.length > 8 ? `<div class="text-[10px] text-txtmuted text-center">+${colItems.length - 8}</div>` : ''}
        </div>`;
      }).join('');
      return;
    }

    calWrap.classList.add('hidden'); listEl.classList.remove('hidden');
    document.getElementById('bulkApproveBtn').classList.toggle('hidden', !(STATE.queueTab === 'needs_review' && items.length > 0));

    const badgeTone = st => {
      if (st === 'FAILED') return 'bg-critical/20 text-critical';
      if (st === 'NEEDS_REVIEW' || st === 'PENDING_VOD') return 'bg-warning/20 text-warning';
      if (st === 'NEW' || st === 'PROCESSING' || st === 'RENDERING' || st === 'APPROVED') return 'bg-accent/20 text-accent';
      return 'bg-success/20 text-success';
    };

    listEl.innerHTML = items.length ? items.map(v => {
      const stTxt = (t('st_labels') && t('st_labels')[v.status]) || v.status;
      return `
      <div class="bento-card p-5 flex flex-col md:flex-row items-start md:items-center justify-between gap-4">
        <div class="flex items-start gap-4 flex-1 min-w-0">
          ${v.status === 'NEEDS_REVIEW' ? `<input type="checkbox" data-qchk="${Number(v.id)}" class="q-chk mt-2 rounded bg-inset border-hairline text-accent" ${STATE.selectedQueueIds.has(v.id)?'checked':''} />` : ''}
          <div class="w-20 h-36 rounded-xl bg-inset border border-hairline shrink-0 relative overflow-hidden flex flex-col items-center justify-between p-1.5 text-[10px]">
            ${v.thumb_url ? `<img src="${escapeHtml(v.thumb_url)}" alt="" class="absolute inset-0 w-full h-full object-cover opacity-75" onerror="this.remove()" />` : ''}
            <span class="relative z-10 px-1.5 py-0.5 rounded-full bg-black/80 ${badgeTone(v.status)} text-center leading-tight">${escapeHtml(stTxt)}</span>
            ${v.has_playable ? `<button data-qplay="${Number(v.id)}" data-qurl="${escapeHtml(v.stream_url)}" class="q-play-btn relative z-10 w-8 h-8 rounded-full bg-black/75 border border-white/25 flex items-center justify-center hover:scale-105 transition-all">▶</button>` : ''}
            <span class="relative z-10 tabular-nums text-txtmuted bg-black/75 px-1.5 rounded">${v.duration ? Math.round(v.duration)+'с' : '—'}</span>
          </div>
          <div class="flex flex-col gap-2 min-w-0 flex-1">
            <div class="flex flex-wrap items-center gap-2">
              <span class="text-[15px] font-semibold">@${escapeHtml(v.account_name)}</span>
              <span class="px-2.5 py-0.5 rounded-full bg-accent/15 text-accent text-[11px]">${escapeHtml(v.platform)}</span>
              ${v.over_tg_50mb ? `<span class="px-2.5 py-0.5 rounded-full bg-warning/15 text-warning border border-warning/30 text-[11px]">⚠️ ${Number(v.file_size_mb)} МБ — больше лимита Telegram 50 МБ</span>` : ''}
            </div>
            <div class="inset-box p-2.5 text-[12px] text-txtmuted flex items-center justify-between gap-3 min-w-0">
              <span class="min-w-0 break-all">${escapeHtml(v.caption || (STATE.lang==='en'?'No caption':'Без подписи'))}</span>
              ${v.caption ? `<button data-copyid="${Number(v.id)}" class="q-copy-btn shrink-0 px-2.5 py-1 rounded-full bg-elevated border border-hairline hover:bg-hoverbg text-[11px]">📋</button>` : ''}
            </div>
            <div class="text-[11px] text-txtmuted">${v.scheduled_human ? `${STATE.lang==='en'?'Scheduled':'План'}: ${escapeHtml(v.scheduled_human)}` : `${STATE.lang==='en'?'Updated':'Обновлено'}: ${escapeHtml(v.updated_human || '—')}`} ${v.error_msg ? `• <span class="text-critical break-all">${escapeHtml(v.error_msg)}</span>` : ''}</div>
          </div>
        </div>
        <div class="flex flex-wrap md:flex-col gap-2 shrink-0">
          ${v.status === 'MANUAL_READY' ? `<button data-qa="${Number(v.id)}:mark-posted" class="q-act-btn px-4 py-2 rounded-full bg-success text-black font-semibold text-[12px]">✓ ${STATE.lang==='en'?'Mark Posted':'Выложено вручную'}</button>${!v.over_tg_50mb ? `<button data-qa="${Number(v.id)}:resend-tg" class="q-act-btn px-4 py-1.5 rounded-full bg-inset border border-hairline text-[12px] hover:bg-hoverbg">📲 ${STATE.lang==='en'?'Resend TG':'Повторить в ТГ'}</button>` : ''}` : ''}
          ${v.status === 'NEEDS_REVIEW' ? `<button data-qa="${Number(v.id)}:approve" class="q-act-btn px-4 py-2 rounded-full bg-accent text-white font-medium text-[12px]">✓ ${STATE.lang==='en'?'Approve':'Одобрить в график'}</button>` : ''}
          ${v.status === 'APPROVED' ? `<button data-qa="${Number(v.id)}:post-now" class="q-act-btn px-4 py-2 rounded-full bg-accent text-white font-medium text-[12px]">🚀 ${STATE.lang==='en'?'Post Now':'Выложить сейчас'}</button>` : ''}
          ${v.status === 'FAILED' ? `<button data-qa="${Number(v.id)}:retry" class="q-act-btn px-4 py-2 rounded-full bg-warning text-black font-semibold text-[12px]">🔄 ${STATE.lang==='en'?'Retry':'Повторить'}</button>` : ''}
          ${v.has_rendered ? `<a href="/api/v2/queue/${Number(v.id)}/download" class="px-4 py-1.5 rounded-full ${v.over_tg_50mb ? 'bg-accent text-white font-medium' : 'bg-inset border border-hairline hover:bg-hoverbg'} text-center text-[12px]">⬇️ ${STATE.lang==='en'?'Download MP4':'Скачать MP4'}</a>` : ''}
          ${v.status !== 'PUBLISHING' ? `<button data-qdel="${Number(v.id)}" class="q-del-btn px-4 py-1.5 rounded-full text-txtmuted hover:text-critical text-[12px]">${STATE.lang==='en'?'Delete':'Удалить'}</button>` : ''}
        </div>
      </div>`;
    }).join('') : `<div class="bento-card p-10 text-center flex flex-col items-center gap-3"><div class="text-txtmuted text-[13px]">${STATE.lang==='en'?'Nothing in this tab yet':'В этой вкладке пока пусто'}</div><div class="flex flex-wrap justify-center gap-2"><button onclick="openImportModal('mp4')" class="px-4 py-2 rounded-full bg-accent text-white text-[12px]">⬆️ ${STATE.lang==='en'?'Upload MP4':'Загрузить MP4'}</button><button onclick="collectTgNow()" class="px-4 py-2 rounded-full bg-inset border border-hairline text-[12px]">⚡ ${STATE.lang==='en'?'Scan TG Circles':'Собрать кружки ТГ'}</button></div></div>`;
  } catch (e) { showToast(e.message); }
}

document.getElementById('queueCalendarWrap').addEventListener('click', ev => {
  const b = ev.target.closest('.cal-play-btn');
  if (b && b.dataset.qurl) openVideoModal(`${STATE.lang==='en'?'Clip':'Ролик'} #${b.dataset.calplay}`, b.dataset.qurl);
});

document.getElementById('queueListContainer').addEventListener('click', async ev => {
  try {
    const qp = ev.target.closest('.q-play-btn');
    if (qp && qp.dataset.qurl) { openVideoModal(`Ролик #${qp.dataset.qplay}`, qp.dataset.qurl); return; }
    const qcp = ev.target.closest('.q-copy-btn');
    if (qcp) {
      const vid = STATE.queueItems.find(x => Number(x.id) === Number(qcp.dataset.copyid));
      if (vid && vid.caption) copyCaptionText(vid.caption);
      return;
    }
    const chk = ev.target.closest('.q-chk');
    if (chk) {
      const id = Number(chk.dataset.qchk);
      if (chk.checked) STATE.selectedQueueIds.add(id); else STATE.selectedQueueIds.delete(id);
      return;
    }
    const qa = ev.target.closest('.q-act-btn');
    if (qa) {
      qa.disabled = true;
      const [id, act] = qa.dataset.qa.split(':');
      try { await api(`/api/v2/queue/${Number(id)}/${act}`, 'POST'); showToast('Готово'); loadQueue(); loadOverview(); }
      finally { qa.disabled = false; }
      return;
    }
    const qd = ev.target.closest('.q-del-btn');
    if (qd) {
      await api(`/api/v2/queue/${Number(qd.dataset.qdel)}`, 'DELETE');
      showToast('Ролик удалён'); loadQueue(); loadOverview();
    }
  } catch (e) { showToast(e.message); }
});

async function bulkApproveVisible() {
  try {
    const visibleIds = new Set((STATE.queueItems || []).map(v => v.id));
    const chosen = Array.from(STATE.selectedQueueIds).filter(id => visibleIds.has(id));
    const ids = chosen.length ? chosen : Array.from(visibleIds);
    if (!ids.length) return;
    const r = await api('/api/v2/queue/bulk-approve', 'POST', { video_ids: ids });
    showToast(`Одобрено роликов: ${r.approved || 0}`);
    STATE.selectedQueueIds.clear();
    loadQueue(); loadOverview();
  } catch (e) { showToast(e.message); }
}

function openPurgeModal() {
  const acc = document.getElementById('qAccountFilter').value || 'all';
  document.getElementById('purgeModalDesc').textContent = `Будут удалены невыложенные ролики из очереди (Площадка: ${STATE.queuePlatform}, Аккаунт: ${acc}). Опубликованные посты сохранятся.`;
  document.getElementById('purgeModal').classList.remove('hidden');
}
async function confirmPurgeQueue() {
  try {
    const acc = document.getElementById('qAccountFilter').value || 'all';
    const r = await api('/api/v2/queue/purge', 'POST', { account_name: acc, platform: STATE.queuePlatform });
    closeModal('purgeModal');
    STATE.selectedQueueIds.clear();
    showToast(`Очищено записей: ${(r.result && (r.result.cleared ?? r.result.deleted_videos)) || 0}`);
    loadQueue(); loadOverview();
  } catch (e) { showToast(e.message); }
}

async function loadAccounts() {
  const seq = ++STATE.reqSeq.accounts;
  try {
    const [d, pr, as] = await Promise.all([api('/api/v2/accounts'), api('/api/v2/presets'), api('/api/v2/assets')]);
    if (seq !== STATE.reqSeq.accounts) return;
    STATE.accountsCache = d.accounts || [];
    document.getElementById('accountsCountBadge').textContent = `(${STATE.accountsCache.length})`;
    const presets = pr.presets || [];
    const covers = as.covers || [];

    const iconMap = {
      instagram: 'bg-gradient-to-tr from-pink-500 to-amber-500 text-white',
      youtube: 'bg-red-600 text-white',
      vk: 'bg-blue-600 text-white',
      tiktok: 'bg-zinc-800 border border-white/20 text-white'
    };

    document.getElementById('accountsGrid').innerHTML = STATE.accountsCache.map(a => {
      const ak = escapeHtml(a.account_key);
      let delivBtns = '';
      if (a.platform === 'instagram') {
        delivBtns = [['api', STATE.lang==='en'?'API Auto':'API Авто'],['trial_reel','Trial Reels'],['manual_tg', STATE.lang==='en'?'Manual TG':'Ручной ТГ']].map(([m, lbl]) =>
          `<button data-acc="${ak}" data-patch="${escapeHtml(JSON.stringify({delivery_mode:m}))}" class="acc-patch-btn py-1.5 rounded-lg ${a.delivery_mode === m ? 'bg-accent text-white' : 'text-txtmuted'}">${lbl}</button>`
        ).join('');
      } else if (a.platform === 'tiktok') {
        delivBtns = [['manual_tg', STATE.lang==='en'?'Manual TG (Live)':'Ручной ТГ (Работает)']].map(([m, lbl]) =>
          `<button data-acc="${ak}" data-patch="${escapeHtml(JSON.stringify({delivery_mode:m}))}" class="acc-patch-btn py-1.5 rounded-lg col-span-2 bg-accent text-white">${lbl}</button>`
        ).join('');
      } else {
        delivBtns = [['api', STATE.lang==='en'?'API Auto':'API Авто'],['manual_tg', STATE.lang==='en'?'Manual TG':'Ручной ТГ']].map(([m, lbl]) =>
          `<button data-acc="${ak}" data-patch="${escapeHtml(JSON.stringify({delivery_mode:m}))}" class="acc-patch-btn py-1.5 rounded-lg ${a.delivery_mode === m ? 'bg-accent text-white' : 'text-txtmuted'}">${lbl}</button>`
        ).join('');
      }

      const hasMatchedPre = presets.some(p => p.preset_key === a.preset_key);
      const presetOpts = (hasMatchedPre ? '' : `<option value="${escapeHtml(a.preset_key)}" selected>${escapeHtml(a.preset_key)}</option>`) +
        presets.map(p => {
          const mark = p.layout_mode === 'circle_bg' ? '' : (STATE.lang==='en'?' (Stream VOD)':' (Стримы)');
          return `<option value="${escapeHtml(p.preset_key)}" ${a.preset_key===p.preset_key?'selected':''}>${escapeHtml(p.name)}${mark}</option>`;
        }).join('');
      const defFile = String(a.default_cover || '').split(/[/\\]/).pop();
      const covOpts = `<option value="">${STATE.lang==='en'?'Auto (First Frame)':'Авто (Первый кадр)'}</option>` + covers.map(c => `<option value="${escapeHtml(c.rel_path || c.filename)}" ${defFile === c.filename ? 'selected' : ''}>${escapeHtml(c.filename)}</option>`).join('');
      const badgeCls = iconMap[a.platform] || 'bg-accent text-white';

      const hrStartOpts = Array.from({length:24}, (_,i) => `<option value="${i}" ${Number(a.active_hours_start)===i?'selected':''}>${String(i).padStart(2,'0')}:00</option>`).join('');
      const hrEndOpts = Array.from({length:24}, (_,i) => i+1).map(h => `<option value="${h}" ${Number(a.active_hours_end)===h?'selected':''}>${String(h).padStart(2,'0')}:00</option>`).join('');

      return `
      <div class="bento-card p-5 flex flex-col justify-between gap-4">
        <div class="flex items-center justify-between gap-3">
          <div class="flex items-center gap-3 min-w-0">
            <div class="w-10 h-10 rounded-xl shrink-0 flex items-center justify-center font-bold text-[12px] ${badgeCls}">${escapeHtml(a.platform.slice(0,2).toUpperCase())}</div>
            <div class="min-w-0">
              <div class="text-[16px] font-semibold truncate">${escapeHtml(a.handle)}</div>
              <div class="text-[11px] text-txtmuted flex items-center gap-2">
                <span>${escapeHtml(a.platform.toUpperCase())} (${ak})</span>
                <span class="${a.has_credentials ? 'text-success' : 'text-warning'}">• ${a.has_credentials ? (STATE.lang==='en'?'Ready':'Ключи ОК') : (STATE.lang==='en'?'No API key':'Нет токена')}</span>
              </div>
            </div>
          </div>
          <span class="shrink-0 px-2.5 py-1 rounded-full text-[11px] ${a.is_paused ? 'bg-critical/15 text-critical' : 'bg-success/15 text-success'}">${a.is_paused ? (STATE.lang==='en'?'Paused':'Пауза') : `${STATE.lang==='en'?'Active':'Активен'} • ${Number(a.posted_today)}/${Number(a.posts_per_day)}`}</span>
        </div>

        <div class="flex flex-col gap-1.5">
          <span class="text-[11px] text-txtmuted">${STATE.lang==='en'?'Delivery Mode':'Способ доставки'}</span>
          <div class="inset-box p-1 grid ${a.platform==='instagram'?'grid-cols-3':'grid-cols-2'} gap-1 text-[12px]">${delivBtns}</div>
          ${a.platform==='instagram' && a.delivery_mode==='trial_reel' ? `<span class="text-[10px] text-success">${STATE.lang==='en'?'Recommended for new IG accounts':'Рекомендуется для новых IG аккаунтов'}</span>` : ''}
          ${a.platform==='tiktok' ? `<div class="inset-box p-2 text-[11px] text-txtmuted">${STATE.lang==='en'?'TikTok auto-API coming soon — ready MP4s push to Telegram bot.':'Авто-пост в TikTok скоро; сейчас готовые MP4 приходят в Telegram для быстрой выкладки.'}</div>` : ''}
        </div>

        ${a.platform === 'instagram' ? `
        <div class="flex flex-col gap-2 text-[12px]">
          <label class="flex items-center justify-between cursor-pointer">
            <span>${STATE.lang==='en'?'Keep rejected Trial Reels off main feed':'Не публиковать отклонённый Trial Reel в ленту'}</span>
            <input type="checkbox" data-acc="${ak}" data-field="trial_fallback_to_feed" data-invert="1" ${!a.trial_fallback_to_feed ? 'checked' : ''} class="acc-chk rounded bg-inset border-hairline text-accent focus:ring-0" />
          </label>
          <label class="flex items-center justify-between">
            <span class="text-txtmuted">${STATE.lang==='en'?'IG Cover':'Обложка IG'}</span>
            <select data-acc="${ak}" data-field="default_cover" class="acc-sel bg-inset border border-hairline rounded-full px-2.5 py-1 text-[11px] max-w-[190px]">${covOpts}</select>
          </label>
        </div>` : ''}

        ${a.platform === 'youtube' ? `
        <div class="flex flex-col gap-1.5 text-[12px]">
          <label class="flex items-center gap-2 cursor-pointer"><input type="checkbox" data-acc="${ak}" data-field="yt_shorts_in_title" data-invert="1" ${!a.yt_shorts_in_title ? 'checked' : ''} class="acc-chk rounded bg-inset border-hairline text-accent" /><span>${STATE.lang==='en'?'Do not add #Shorts to title':'Не добавлять #Shorts в заголовок'}</span></label>
        </div>` : ''}

        ${a.platform === 'vk' ? `
        <div class="grid grid-cols-2 gap-2 text-[12px]">
          <label class="flex flex-col gap-1"><span class="text-txtmuted text-[11px]">${STATE.lang==='en'?'VK Format':'Формат VK'}</span>
            <select data-acc="${ak}" data-field="vk_mode" class="acc-sel bg-inset border border-hairline rounded-lg px-2 py-1 text-[12px]">
              <option value="clips" ${a.vk_mode==='clips'?'selected':''}>VK Клипы</option>
              <option value="video" ${a.vk_mode==='video'?'selected':''}>VK Видео</option>
            </select>
          </label>
          <label class="flex flex-col gap-1"><span class="text-txtmuted text-[11px]">${STATE.lang==='en'?'Group ID (-)':'ID группы (минус)'}</span>
            <input type="text" data-acc="${ak}" data-field="vk_group_id" value="${escapeHtml(a.vk_group_id)}" placeholder="-214890123" class="acc-inp bg-inset border border-hairline rounded-lg px-2 py-1 text-[12px]" />
          </label>
        </div>` : ''}

        <div class="grid grid-cols-2 sm:grid-cols-3 gap-2 text-[12px]">
          <label class="flex flex-col gap-1"><span class="text-txtmuted text-[11px]">${STATE.lang==='en'?'Studio Preset':'Шаблон Студии'}</span>
            <select data-acc="${ak}" data-field="preset_key" class="acc-sel bg-inset border border-hairline rounded-lg px-2 py-1 text-[12px]">${presetOpts}</select>
          </label>
          <label class="flex flex-col gap-1"><span class="text-txtmuted text-[11px]">${STATE.lang==='en'?'Posts / day':'Постов / день'}</span>
            <input type="number" min="1" max="100" step="1" data-acc="${ak}" data-field="posts_per_day" data-num="1" value="${Number(a.posts_per_day)}" class="acc-inp bg-inset border border-hairline rounded-lg px-2 py-1 text-[12px] tabular-nums" />
          </label>
          <label class="flex flex-col gap-1 col-span-2 sm:col-span-1"><span class="text-txtmuted text-[11px]">${STATE.lang==='en'?'Timezone':'Часовой пояс'}</span>
            <select data-acc="${ak}" data-field="timezone" class="acc-sel bg-inset border border-hairline rounded-lg px-2 py-1 text-[12px]">
              <option ${a.timezone==='Europe/Moscow'?'selected':''}>Europe/Moscow</option>
              <option ${a.timezone==='Europe/Kyiv'?'selected':''}>Europe/Kyiv</option>
              <option ${a.timezone==='Asia/Almaty'?'selected':''}>Asia/Almaty</option>
              <option ${a.timezone==='UTC'?'selected':''}>UTC</option>
            </select>
          </label>
        </div>

        <div class="flex flex-wrap items-center justify-between gap-2 text-[11px] text-txtmuted">
          <div class="flex items-center gap-1.5">
            <span>${STATE.lang==='en'?'Hours:':'Часы выкладки:'}</span>
            <select data-acc="${ak}" data-field="active_hours_start" data-num="1" class="acc-sel bg-inset border border-hairline rounded-lg pl-2.5 pr-7 py-1 text-[11px]">${hrStartOpts}</select>
            <span>–</span>
            <select data-acc="${ak}" data-field="active_hours_end" data-num="1" class="acc-sel bg-inset border border-hairline rounded-lg pl-2.5 pr-7 py-1 text-[11px]">${hrEndOpts}</select>
          </div>
          <div class="flex flex-wrap gap-1">${(a.linked_sources || []).map(ls => `<span class="px-2 py-0.5 rounded-full bg-inset border border-hairline text-[10px]">${escapeHtml(ls)}</span>`).join('')}</div>
        </div>

        <div id="accTestRes_${ak}" class="hidden inset-box p-2.5 text-[11px] text-txtmuted"></div>

        <div class="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-hairline text-[12px]">
          <div class="flex items-center gap-1.5">
            <button data-test-acc="${ak}" class="acc-test-btn px-3 py-1.5 rounded-full bg-inset border border-hairline hover:bg-hoverbg">🔌 ${STATE.lang==='en'?'Check Settings':'Проверить'}</button>
            <button data-clone-acc="${ak}" class="acc-clone-btn px-3 py-1.5 rounded-full bg-inset border border-hairline hover:bg-hoverbg">📋 ${STATE.lang==='en'?'Clone':'Клонировать'}</button>
          </div>
          <div class="flex items-center gap-1.5">
            <button data-acc="${ak}" data-patch="${escapeHtml(JSON.stringify({is_paused: !a.is_paused}))}" class="acc-patch-btn px-3 py-1.5 rounded-full bg-inset border border-hairline hover:bg-hoverbg">${a.is_paused ? (STATE.lang==='en'?'Resume':'Возобновить') : (STATE.lang==='en'?'Pause':'Пауза')}</button>
            <button data-del-acc="${ak}" class="acc-del-btn px-2.5 py-1.5 rounded-full border border-critical/30 text-critical hover:bg-critical/10 text-[11px]">🗑</button>
          </div>
        </div>
      </div>`;
    }).join('') || `<div class="col-span-full bento-card p-8 text-center text-txtmuted">${STATE.lang==='en'?'Connect your first social account':'Подключите первый аккаунт'}</div>`;
  } catch (e) { showToast(e.message); }
}

document.getElementById('accountsGrid').addEventListener('click', async ev => {
  try {
    const pbtn = ev.target.closest('.acc-patch-btn');
    if (pbtn) {
      await api(`/api/v2/accounts/${encodeURIComponent(pbtn.dataset.acc)}`, 'PATCH', JSON.parse(pbtn.dataset.patch));
      showToast('Сохранено'); return loadAccounts();
    }
    const tbtn = ev.target.closest('.acc-test-btn');
    if (tbtn) {
      const ak = tbtn.dataset.testAcc;
      const r = await api(`/api/v2/accounts/${encodeURIComponent(ak)}/test`, 'POST');
      const box = document.getElementById(`accTestRes_${ak}`);
      if (box) { box.textContent = r.message || 'OK'; box.classList.remove('hidden'); }
      return;
    }
    const dbtn = ev.target.closest('.acc-del-btn');
    if (dbtn) {
      dbtn.disabled = true;
      const ak = dbtn.dataset.delAcc;
      try { await api(`/api/v2/accounts/${encodeURIComponent(ak)}`, 'DELETE'); showToast(STATE.lang==='en'?'Account deleted':'Профиль удалён'); loadAccounts(); loadOverview(); }
      finally { dbtn.disabled = false; }
      return;
    }
    const cbtn = ev.target.closest('.acc-clone-btn');
    if (cbtn) {
      const srcKey = cbtn.dataset.cloneAcc;
      STATE.cloneSourceKey = srcKey;
      document.getElementById('cloneSourceLabel').textContent = `@${srcKey}`;
      const others = (STATE.accountsCache || []).filter(x => x.account_key !== srcKey);
      document.getElementById('cloneTargetSelect').innerHTML = others.map(x => `<option value="${escapeHtml(x.account_key)}">${escapeHtml(x.handle)} (${escapeHtml(x.platform)})</option>`).join('') || '<option value="">Нет второго аккаунта</option>';
      document.getElementById('btnCloneSubmit').disabled = others.length === 0;
      document.getElementById('cloneModal').classList.remove('hidden');
    }
  } catch (e) { showToast(e.message); }
});

async function submitCloneQueue() {
  const target = document.getElementById('cloneTargetSelect').value;
  if (!target || !STATE.cloneSourceKey) return showToast('Нет целевого аккаунта');
  try {
    const r = await api('/api/v2/accounts/clone-queue', 'POST', { source_account: STATE.cloneSourceKey, target_account: target });
    closeModal('cloneModal');
    showToast(`Клонировано роликов: ${(r.result && r.result.cloned) || 0}`);
    loadOverview(); loadQueue();
  } catch (e) { showToast(e.message); }
}

document.getElementById('accountsGrid').addEventListener('keydown', ev => {
  if (ev.key === 'Enter' && ev.target.classList.contains('acc-inp')) {
    ev.preventDefault();
    ev.target.blur();
  }
});

document.getElementById('accountsGrid').addEventListener('change', async ev => {
  const el = ev.target.closest('.acc-chk, .acc-sel, .acc-inp');
  if (!el) return;
  try {
    let val = el.type === 'checkbox' ? (el.dataset.invert ? !el.checked : el.checked) : el.value;
    if (el.dataset.num) {
      const parsed = parseInt(String(val).trim(), 10);
      if (!Number.isFinite(parsed) || parsed < 1 || parsed > 100) {
        showToast(STATE.lang==='en'?'Enter integer from 1 to 100':'Введите целое число от 1 до 100');
        return loadAccounts();
      }
      val = parsed;
    }
    await api(`/api/v2/accounts/${encodeURIComponent(el.dataset.acc)}`, 'PATCH', { [el.dataset.field]: val });
    showToast(STATE.lang==='en'?'Updated':'Обновлено');
    loadAccounts();
    loadOverview();
  } catch (e) { showToast(e.message); loadAccounts(); }
});

function setAssetTab(tb) {
  STATE.assetTab = tb;
  document.getElementById('assetSubFilterRow').classList.toggle('hidden', tb !== 'satisfying');
  document.getElementById('assetSatCatSelect').classList.toggle('hidden', tb !== 'satisfying');
  document.getElementById('assetBgAccountSelect').classList.toggle('hidden', tb !== 'backgrounds');
  const inp = document.getElementById('assetUploadInput');
  const lbl = document.getElementById('assetUploadLabel');
  if (tb === 'music') { inp.accept = '.mp3,.m4a,.wav,.ogg'; lbl.textContent = STATE.lang==='en'?'+ Upload Track':'+ Загрузить трек'; }
  else if (tb === 'covers') { inp.accept = '.jpg,.jpeg,.png,.webp'; lbl.textContent = STATE.lang==='en'?'+ Upload Cover':'+ Загрузить обложку'; }
  else if (tb === 'backgrounds') { inp.accept = '.mp4,.mov'; lbl.textContent = STATE.lang==='en'?'+ Upload 9:16 BG':'+ Загрузить фон'; }
  else { inp.accept = '.mp4,.mov,.m4v'; lbl.textContent = STATE.lang==='en'?'+ Upload Clip':'+ Загрузить клип'; }
  loadAssets();
}

function setSatFilter(sf) {
  STATE.satFilter = sf;
  renderAssetsGrid();
}

async function loadAssets() {
  const seq = ++STATE.reqSeq.assets;
  try {
    const bgSel = document.getElementById('assetBgAccountSelect');
    const accQuery = bgSel && bgSel.value ? `?account_name=${encodeURIComponent(bgSel.value)}` : '';
    const [d, accRes] = await Promise.all([api(`/api/v2/assets${accQuery}`), api('/api/v2/accounts')]);
    if (seq !== STATE.reqSeq.assets) return;
    STATE.assetsCache = d;

    const accList = accRes.accounts || [];
    const curBgAcc = bgSel.value || d.target_account || (accList[0]?.account_key) || 'acc1';
    bgSel.innerHTML = accList.map(a => `<option value="${escapeHtml(a.account_key)}" ${a.account_key===curBgAcc?'selected':''}>${escapeHtml(a.handle)}</option>`).join('') || '<option value="acc1">@acc1</option>';

    const tabNames = {
      satisfying: `${STATE.lang==='en'?'🍭 Satisfying Clips':'🍭 Залипалки'} (${(d.satisfying||[]).length})`,
      backgrounds: `${STATE.lang==='en'?'🎨 9:16 Backgrounds':'🎨 Фоны 9:16'} (${(d.backgrounds||[]).length})`,
      music: `${STATE.lang==='en'?'🎵 Music':'🎵 Музыка'} (${(d.music||[]).length})`,
      covers: `${STATE.lang==='en'?'🏷️ IG Covers':'🏷️ Обложки IG'} (${(d.covers||[]).length})`
    };
    document.querySelectorAll('.at-btn').forEach(b => {
      const k = b.dataset.at; const a = k === STATE.assetTab;
      b.textContent = tabNames[k] || k;
      b.className = `at-btn px-3.5 py-1.5 rounded-full text-[13px] font-medium ${a ? 'bg-accent/15 text-accent border border-accent/30' : 'text-txtmuted hover:text-txtprimary'}`;
    });

    renderAssetsGrid();
  } catch (e) { showToast(e.message); }
}

function renderAssetsGrid() {
  const d = STATE.assetsCache || {};
  const grid = document.getElementById('assetsGrid');
  document.querySelectorAll('#assetsGrid audio').forEach(a => a.pause());

  if (STATE.assetTab === 'satisfying') {
    const allSat = d.satisfying || [];
    const cats = Array.from(new Set(allSat.map(x => x.category).filter(Boolean)));
    const pills = [
      ['all', `${STATE.lang==='en'?'All':'Все'} (${allSat.length})`],
      ['shared', `${STATE.lang==='en'?'System Base':'Общая база'} (${allSat.filter(x=>x.is_system_shared).length})`],
      ['mine', `${STATE.lang==='en'?'My Uploads':'Мои загрузки'} (${allSat.filter(x=>!x.is_system_shared).length})`],
      ...cats.map(cat => [cat, cat])
    ];
    document.getElementById('assetSubFilterRow').innerHTML = pills.map(([k, lbl]) => `
      <button data-sat-filter="${escapeHtml(k)}" class="sat-flt-btn px-3 py-1 rounded-full text-[12px] font-medium ${STATE.satFilter===k ? 'bg-white text-black' : 'bg-elevated border border-hairline text-txtmuted'}">${escapeHtml(lbl)}</button>
    `).join('');

    let items = allSat;
    if (STATE.satFilter === 'shared') items = items.filter(x => x.is_system_shared);
    else if (STATE.satFilter === 'mine') items = items.filter(x => !x.is_system_shared);
    else if (STATE.satFilter !== 'all') items = items.filter(x => x.category === STATE.satFilter);

    grid.innerHTML = items.length ? items.map(a => `
      <div class="bento-card p-3 flex flex-col gap-2.5">
        <div class="aspect-[9/16] max-h-64 rounded-xl bg-inset relative overflow-hidden flex items-center justify-center border border-hairline">
          ${a.thumb_url ? `<img src="${escapeHtml(a.thumb_url)}" alt="" class="w-full h-full object-cover" onerror="this.remove()" />` : ''}
          <span class="absolute top-2 right-2 px-2 py-0.5 rounded-full bg-black/75 text-[11px] tabular-nums">${Math.floor(a.duration_s/60)}:${String(Math.floor(a.duration_s%60)).padStart(2,'0')}</span>
          ${!a.is_system_shared ? `<button data-del-sat="${Number(a.id)}" class="del-sat-btn absolute top-2 left-2 px-2 py-0.5 rounded-full bg-black/75 text-critical text-[11px]">🗑</button>` : ''}
          ${a.stream_url ? `<button data-play-url="${escapeHtml(a.stream_url)}" data-play-title="${escapeHtml(a.display_name)}" class="play-asset-btn absolute w-11 h-11 rounded-full bg-black/65 border border-white/30 flex items-center justify-center hover:scale-110 transition-all">▶</button>` : `<span class="text-[11px] text-txtmuted">${STATE.lang==='en'?'No MP4':'Нет MP4'}</span>`}
        </div>
        <span class="self-start px-2 py-0.5 rounded-full text-[10px] ${a.is_system_shared ? 'bg-success/15 text-success' : 'bg-accent/15 text-accent'}">${a.is_system_shared ? (STATE.lang==='en'?'System Base • 0 MB':'Общая база • 0 МБ') : (STATE.lang==='en'?'My Upload':'Моя загрузка')}</span>
        <div class="text-[13px] font-medium truncate">${escapeHtml(a.display_name)}</div>
      </div>`).join('') : `<div class="col-span-full bento-card p-8 text-center text-txtmuted text-[13px]">${STATE.lang==='en'?'No clips in this category yet':'Пока нет клипов в этой категории'}</div>`;
    return;
  }

  if (STATE.assetTab === 'backgrounds') {
    const bgs = d.backgrounds || [];
    grid.innerHTML = bgs.length ? bgs.map(item => `
      <div class="bento-card p-3 flex flex-col gap-2.5">
        <div class="aspect-[9/16] max-h-64 rounded-xl bg-inset relative overflow-hidden flex items-center justify-center border border-hairline">
          <img src="${escapeHtml(item.thumb_url)}" alt="" class="w-full h-full object-cover" onerror="this.remove()" />
          <button data-del-bg="${escapeHtml(item.account)}:${escapeHtml(item.filename)}" class="del-bg-btn absolute top-2 left-2 px-2 py-0.5 rounded-full bg-black/75 text-critical text-[11px]">🗑</button>
          ${item.is_video ? `<button data-play-url="${escapeHtml(item.stream_url)}" data-play-title="${escapeHtml(item.filename)}" class="play-asset-btn absolute w-11 h-11 rounded-full bg-black/65 border border-white/30 flex items-center justify-center hover:scale-110 transition-all">▶</button>` : ''}
        </div>
        <div class="flex items-center justify-between gap-2">
          <div class="truncate text-[13px] font-medium">${escapeHtml(item.filename)}</div>
          <span class="text-[11px] text-txtmuted tabular-nums shrink-0">${(Number(item.size_bytes)/(1024*1024)).toFixed(1)} МБ</span>
        </div>
      </div>`).join('') : `<div class="col-span-full bento-card p-8 text-center text-txtmuted text-[13px]">${STATE.lang==='en'?'No backgrounds yet':'Фоны пока не загружены'}</div>`;
    return;
  }

  if (STATE.assetTab === 'music') {
    const tracks = d.music || [];
    grid.innerHTML = tracks.length ? tracks.map(item => `
      <div class="bento-card p-4 flex flex-col gap-3">
        <div class="flex items-center justify-between gap-2">
          <div class="truncate text-[13px] font-medium">🎵 ${escapeHtml(item.filename)}</div>
          <div class="flex items-center gap-2 shrink-0">
            <span class="text-[11px] text-txtmuted tabular-nums">${(Number(item.size_bytes)/(1024*1024)).toFixed(1)} МБ</span>
            <button data-del-mus="${escapeHtml(item.filename)}" class="del-mus-btn text-critical text-[12px]">🗑</button>
          </div>
        </div>
        <audio controls preload="none" src="${escapeHtml(item.stream_url)}" class="w-full h-9"></audio>
      </div>`).join('') : `<div class="col-span-full bento-card p-8 text-center text-txtmuted text-[13px]">${STATE.lang==='en'?'No music tracks yet':'Музыкальных треков пока нет'}</div>`;
    return;
  }

  const covers = d.covers || [];
  grid.innerHTML = covers.length ? covers.map(item => `
    <div class="bento-card p-3 flex flex-col gap-2.5">
      <div class="relative aspect-[9/16] max-h-60 rounded-xl overflow-hidden bg-inset border border-hairline">
        <img data-img-title="${escapeHtml(item.filename)}" data-img-url="${escapeHtml(item.thumb_url)}" src="${escapeHtml(item.thumb_url)}" alt="" class="cov-preview-img w-full h-full object-cover cursor-pointer" />
        ${!item.is_sample ? `<button data-del-cov="${escapeHtml(item.filename)}" class="del-cov-btn absolute top-2 left-2 px-2 py-0.5 rounded-full bg-black/75 text-critical text-[11px]">🗑</button>` : ''}
      </div>
      <div class="flex items-center justify-between gap-2">
        <div class="truncate text-[13px]">${escapeHtml(item.filename)}</div>
        <span class="text-[11px] text-txtmuted tabular-nums shrink-0">${(Number(item.size_bytes)/1024).toFixed(0)} КБ</span>
      </div>
      <button data-set-cov="${escapeHtml(item.rel_path || item.filename)}" data-is-def="${item.is_default ? '1' : '0'}" class="set-cov-btn px-3 py-1.5 rounded-full text-[11px] ${item.is_default?'bg-success/15 text-success':'bg-inset border border-hairline hover:bg-hoverbg'}">${item.is_default?(STATE.lang==='en'?'✓ Default IG Cover (Click to clear)':'✓ Главная обложка IG (снять)'):(STATE.lang==='en'?'Set Default IG Cover':'Сделать обложкой IG')}</button>
    </div>`).join('') : `<div class="col-span-full bento-card p-8 text-center text-txtmuted text-[13px]">${STATE.lang==='en'?'No covers yet':'Обложек пока нет'}</div>`;
}

document.getElementById('assetSubFilterRow').addEventListener('click', ev => {
  const b = ev.target.closest('.sat-flt-btn');
  if (b && b.dataset.satFilter !== undefined) setSatFilter(b.dataset.satFilter);
});

document.getElementById('assetsGrid').addEventListener('play', ev => {
  if (ev.target && ev.target.tagName === 'AUDIO') {
    document.querySelectorAll('#assetsGrid audio').forEach(a => { if (a !== ev.target) a.pause(); });
  }
}, true);

document.getElementById('assetsGrid').addEventListener('click', async ev => {
  try {
    const pb = ev.target.closest('.play-asset-btn');
    if (pb) { openVideoModal(pb.dataset.playTitle, pb.dataset.playUrl); return; }
    const ci = ev.target.closest('.cov-preview-img');
    if (ci) { openImageModal(ci.dataset.imgTitle, ci.dataset.imgUrl); return; }
    const ds = ev.target.closest('.del-sat-btn');
    if (ds) { await api(`/api/v2/assets/satisfying/${Number(ds.dataset.delSat)}`, 'DELETE'); showToast('Удалено'); return loadAssets(); }
    const db = ev.target.closest('.del-bg-btn');
    if (db) {
      const [acc, fn] = db.dataset.delBg.split(':');
      await api(`/api/assets/backgrounds/${encodeURIComponent(acc)}/${encodeURIComponent(fn)}`, 'DELETE');
      showToast('Фон удалён'); return loadAssets();
    }
    const dm = ev.target.closest('.del-mus-btn');
    if (dm) { await api(`/api/assets/music/${encodeURIComponent(dm.dataset.delMus)}`, 'DELETE'); showToast('Трек удалён'); return loadAssets(); }
    const dc = ev.target.closest('.del-cov-btn');
    if (dc) { await api(`/api/assets/covers/${encodeURIComponent(dc.dataset.delCov)}`, 'DELETE'); showToast('Обложка удалена'); return loadAssets(); }
    const cb = ev.target.closest('.set-cov-btn');
    if (cb) {
      const nextCov = cb.dataset.isDef === '1' ? '' : cb.dataset.setCov;
      await api('/api/settings/default-cover', 'POST', { cover_path: nextCov });
      showToast(nextCov ? 'Обложка установлена' : 'Сброшено на авто'); return loadAssets();
    }
  } catch (e) { showToast(e.message); }
});

async function uploadAssetForTab(inp) {
  if (!inp.files || !inp.files[0]) return;
  const fd = new FormData(); fd.append('file', inp.files[0]);
  try {
    if (STATE.assetTab === 'music') await api('/api/assets/music/upload', 'POST', fd);
    else if (STATE.assetTab === 'covers') await api('/api/assets/covers/upload', 'POST', fd);
    else if (STATE.assetTab === 'backgrounds') {
      const acc = document.getElementById('assetBgAccountSelect').value || STATE.assetsCache.target_account || 'acc1';
      await api(`/api/assets/backgrounds/${encodeURIComponent(acc)}/upload`, 'POST', fd);
    } else {
      fd.append('category', document.getElementById('assetSatCatSelect').value || 'Мои клипы');
      await api('/api/v2/assets/satisfying/upload', 'POST', fd);
    }
    showToast(STATE.lang==='en'?'Uploaded!':'Загружено!'); loadAssets();
  } catch (e) { showToast(e.message); }
  finally { inp.value = ''; }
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
  const list = (STATE.logsCache || []).filter(l => STATE.logFilter === 'ALL' || l.level === STATE.logFilter);
  document.getElementById('logsConsole').innerHTML = list.map(l => `
    <div class="flex items-start gap-2"><span class="px-1.5 rounded text-[10px] shrink-0 ${l.level==='ERROR'?'bg-critical/20 text-critical':l.level==='WARN'?'bg-warning/20 text-warning':'bg-accent/15 text-accent'}">${escapeHtml(l.level)}</span><span class="text-txtmuted break-all">${escapeHtml(l.line)}</span></div>`).join('');
}

async function loadSettings() {
  const seq = ++STATE.reqSeq.settings;
  try {
    const d = await api('/api/v2/settings');
    if (seq !== STATE.reqSeq.settings) return;
    const ws = d.workspace || {};
    document.getElementById('wsIdBadge').textContent = ws.workspace_key || 'ws_94a2f';
    document.getElementById('wsNameInput').value = ws.name || 'Reels Agency #1';
    document.getElementById('wsTzSelect').value = ws.timezone || 'Europe/Moscow';
    document.getElementById('wsTgLinkedBadge').textContent = ws.tg_linked_username || '@bot';
    document.getElementById('wsTgReview').checked = Boolean(ws.tg_notify_review ?? 1);
    document.getElementById('wsTgManual').checked = Boolean(ws.tg_notify_manual ?? 1);
    document.getElementById('wsTgSummary').checked = Boolean(ws.tg_notify_summary ?? 0);

    const setStatusPill = (id, on, onTxt, offTxt) => {
      const el = document.getElementById(id);
      el.textContent = on ? onTxt : offTxt;
      el.className = `px-2.5 py-0.5 rounded-full text-[11px] ${on ? 'bg-success/15 text-success' : 'bg-inset text-txtmuted'}`;
    };
    setStatusPill('badgeGroq', ws.groq_api_key_set, STATE.lang==='en'?'Active':'Активен', STATE.lang==='en'?'Key Not Set':'Не настроен');
    setStatusPill('badgeGemini', ws.gemini_api_key_set, STATE.lang==='en'?'Active':'Активен', STATE.lang==='en'?'Key Not Set':'Не настроен');
    setStatusPill('badgeR2', d.r2_configured, STATE.lang==='en'?'R2 Connected':'R2 Подключено', STATE.lang==='en'?'Not Configured':'Не настроено');

    const q = d.quotas || {};
    document.getElementById('planTierBadge').textContent = String(q.plan_tier || 'starter').toUpperCase();
    document.getElementById('qAccVal').textContent = `${q.accounts_used || 0} / ${q.accounts_limit || 5}`;
    document.getElementById('qAccBar').style.width = `${Math.min(100, ((q.accounts_used || 0) / (q.accounts_limit || 5)) * 100)}%`;
    document.getElementById('qAsrVal').textContent = `${q.asr_minutes_used || 0} / ${q.asr_minutes_limit || 120} min`;
    document.getElementById('qAsrBar').style.width = `${Math.min(100, ((q.asr_minutes_used || 0) / (q.asr_minutes_limit || 120)) * 100)}%`;
    document.getElementById('qPersVal').textContent = `${q.personal_mb_used || 0} / ${q.personal_mb_limit || 2048} MB`;
    document.getElementById('qPersBar').style.width = `${Math.min(100, ((q.personal_mb_used || 0) / (q.personal_mb_limit || 2048)) * 100)}%`;

    const bd = d.storage?.breakdown || {};
    const tot = Math.max(1, Number(bd.total_mb || 500));
    const segs = [
      ['bg-accent', Number(bd.uploads_mb || 0) + Number(bd.db_mb || 0)],
      ['bg-success', Number(bd.rendered_mb || 0)],
      ['bg-warning', Number(bd.raw_mb || 0) + Number(bd.other_mb || 0)]
    ];
    document.getElementById('storageSegmentedBar').innerHTML = segs.map(([cls, mb]) => `<div class="${cls} h-full" style="width:${Math.min(100, (mb/tot)*100).toFixed(1)}%"></div>`).join('');
    document.getElementById('settingsStorageMeta').textContent = `${STATE.lang==='en'?'Used':'Занято'} ${d.storage.used_gb}/${d.storage.quota_gb} GB • Ассеты: ${bd.uploads_mb||0} MB • Очередь: ${(Number(bd.rendered_mb||0)+Number(bd.raw_mb||0)).toFixed(1)} MB • Свободно: ${bd.free_mb||0} MB`;
    STATE.logsCache = d.logs || [];
    renderLogs();
  } catch (e) { showToast(e.message); }
}

async function saveWorkspaceSettings() {
  try {
    await api('/api/v2/settings/workspace', 'PATCH', {
      name: document.getElementById('wsNameInput').value.trim() || 'Reels Agency #1',
      timezone: document.getElementById('wsTzSelect').value,
      tg_notify_review: document.getElementById('wsTgReview').checked ? 1 : 0,
      tg_notify_manual: document.getElementById('wsTgManual').checked ? 1 : 0,
      tg_notify_summary: document.getElementById('wsTgSummary').checked ? 1 : 0,
    });
    showToast(STATE.lang==='en'?'Settings saved!':'Настройки сохранены!'); loadOverview();
  } catch (e) { showToast(e.message); }
}

async function cleanupServerCache() {
  try { const r = await api('/api/v2/settings/cleanup-cache', 'POST'); showToast(`Очищено: ${r.cleaned?.freed_mb || 0} МБ`); loadSettings(); loadOverview(); }
  catch (e) { showToast(e.message); }
}

function openImportModal(tab = 'mp4') {
  document.getElementById('modalVodUrl').value = '';
  document.getElementById('modalMp4Caption').value = '';
  document.getElementById('modalMp4File').value = '';
  switchImportTab(tab);
  api('/api/v2/accounts').then(d => {
    document.getElementById('modalMp4Account').innerHTML = (d.accounts || []).map(a => `<option value="${escapeHtml(a.account_key)}">${escapeHtml(a.handle)} (${escapeHtml(a.platform)})</option>`).join('') || '<option value="acc1">acc1</option>';
  }).catch(()=>{});
  document.getElementById('importModal').classList.remove('hidden');
}
function closeModal(id) { document.getElementById(id).classList.add('hidden'); }
function switchImportTab(tb) {
  document.getElementById('impPaneVod').classList.toggle('hidden', tb !== 'vod');
  document.getElementById('impPaneVod').classList.toggle('flex', tb === 'vod');
  document.getElementById('impPaneMp4').classList.toggle('hidden', tb !== 'mp4');
  document.getElementById('impPaneMp4').classList.toggle('flex', tb === 'mp4');
  document.getElementById('impTabVod').className = `px-3 py-1.5 rounded-full ${tb==='vod'?'bg-accent text-white':'bg-inset border border-hairline text-txtmuted'}`;
  document.getElementById('impTabMp4').className = `px-3 py-1.5 rounded-full ${tb==='mp4'?'bg-accent text-white':'bg-inset border border-hairline text-txtmuted'}`;
}
async function submitVodModal() {
  const url = document.getElementById('modalVodUrl').value.trim();
  if (!url) return showToast('Вставьте ссылку на VOD');
  const fd = new FormData(); fd.append('url', url);
  try { const r = await api('/api/v2/sources/scan-vod', 'POST', fd); closeModal('importModal'); showToast(r.message); goScreen('sources', 'streamers'); }
  catch (e) { showToast(e.message); }
}
async function submitMp4Modal() {
  const f = document.getElementById('modalMp4File').files[0];
  if (!f) return showToast('Выберите MP4 файл');
  const btn = document.getElementById('btnSubmitMp4');
  btn.disabled = true;
  const fd = new FormData();
  fd.append('file', f);
  fd.append('account_name', document.getElementById('modalMp4Account').value || 'acc1');
  fd.append('caption', document.getElementById('modalMp4Caption').value);
  try { await api('/api/v2/upload-mp4', 'POST', fd); closeModal('importModal'); showToast('MP4 загружен в очередь!'); goScreen('queue', 'scheduled'); }
  catch (e) { showToast(e.message); }
  finally { btn.disabled = false; }
}

function syncSourceAutoToggle() {
  const st = document.getElementById('srcModalType').value;
  const chk = document.getElementById('srcModalAuto');
  const isTg = st === 'tg_channel';
  chk.disabled = !isTg;
  if (!isTg) chk.checked = false;
}

function openAddSourceModal(defaultType = 'tg_channel') {
  document.getElementById('srcModalType').value = defaultType;
  document.getElementById('srcModalHandle').value = '';
  syncSourceAutoToggle();
  api('/api/v2/accounts').then(d => {
    const accs = d.accounts || [];
    document.getElementById('srcModalTargets').innerHTML = accs.map(a => `
      <label class="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-elevated border border-hairline cursor-pointer">
        <input type="checkbox" class="src-tgt-chk rounded text-accent" value="${escapeHtml(a.account_key)}" />
        <span>${escapeHtml(a.handle)}</span>
      </label>`).join('') || '<span class="text-txtmuted">Нет аккаунтов</span>';
  }).catch(()=>{});
  document.getElementById('sourceModal').classList.remove('hidden');
}
async function submitNewSource() {
  try {
    const stype = document.getElementById('srcModalType').value;
    const targets = Array.from(document.querySelectorAll('.src-tgt-chk:checked')).map(c => c.value);
    await api('/api/v2/sources', 'POST', {
      source_type: stype,
      handle_or_url: document.getElementById('srcModalHandle').value.trim(),
      distribution_mode: document.getElementById('srcModalDist').value,
      target_accounts: targets,
      min_duration_s: Number(document.getElementById('srcModalMin').value || 3),
      max_duration_s: Number(document.getElementById('srcModalMax').value || 85),
      max_queue_buffer: Number(document.getElementById('srcModalBuf').value || 25),
      auto_collect_enabled: document.getElementById('srcModalAuto').checked
    });
    closeModal('sourceModal'); showToast('Источник добавлен');
    goScreen('sources', stype === 'tg_channel' ? 'tg' : 'streamers');
  } catch (e) { showToast(e.message); }
}

function syncAccModalDeliveryOpts() {
  const p = document.getElementById('accModalPlat').value;
  const sel = document.getElementById('accModalDeliv');
  if (p === 'instagram') {
    sel.innerHTML = '<option value="manual_tg">Ручной ТГ (без следа бота — рекомендуется)</option><option value="trial_reel">Trial Reels (Instagram)</option><option value="api">API Автопост</option>';
  } else if (p === 'tiktok') {
    sel.innerHTML = '<option value="manual_tg">Ручной ТГ (MP4 в Telegram бот)</option>';
  } else {
    sel.innerHTML = '<option value="manual_tg">Ручной ТГ (рекомендуется)</option><option value="api">API Автопост</option>';
  }
}

function openAddAccountModal() {
  document.getElementById('accModalKey').value = '';
  document.getElementById('accModalHandle').value = '';
  syncAccModalDeliveryOpts();
  document.getElementById('accountModal').classList.remove('hidden');
}
async function submitNewAccount() {
  const key = document.getElementById('accModalKey').value.trim();
  const handle = document.getElementById('accModalHandle').value.trim();
  if (!/^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$/.test(key)) return showToast('Ключ: только латиница/цифры/_/- (без точек и пробелов)');
  try {
    const payload = {
      platform: document.getElementById('accModalPlat').value,
      delivery_mode: document.getElementById('accModalDeliv').value
    };
    if (handle) payload.handle = handle;
    await api(`/api/v2/accounts/${encodeURIComponent(key)}`, 'PATCH', payload);
    closeModal('accountModal'); showToast('Профиль создан'); loadAccounts(); loadOverview();
  } catch (e) { showToast(e.message); }
}

document.addEventListener('click', ev => {
  const pop = document.getElementById('notifPopover');
  const btn = document.getElementById('notifBtn');
  if (!pop.classList.contains('hidden') && !pop.contains(ev.target) && !btn.contains(ev.target)) {
    pop.classList.add('hidden');
  }
});

document.addEventListener('keydown', ev => {
  if (ev.key === 'Escape') {
    document.getElementById('notifPopover').classList.add('hidden');
    document.getElementById('mobileMoreDrawer').classList.add('hidden');
    ['importModal', 'sourceModal', 'accountModal', 'presetModal', 'cloneModal', 'purgeModal'].forEach(closeModal);
    closeVideoModal();
  }
});

setInterval(() => {
  updateLiveClock();
  if (STATE.screen === 'overview') loadOverview();
  else if (STATE.screen === 'queue' && STATE.worker.busy) loadQueue();
}, 15000);

document.addEventListener('DOMContentLoaded', () => {
  try {
    if (localStorage.getItem('rf_v2_hide_guide') === '1') {
      document.getElementById('workflowGuideCard').classList.add('hidden');
    }
  } catch (e) {}
  applyLang('ru');
  goScreen('overview');
});
</script>
</body>
</html>
"""


@router.get("/v2", response_class=HTMLResponse)
@router.get("/v2/", response_class=HTMLResponse)
def studio_v2_page():
    """Serves the 7-screen Reels Factory v2 Pro Studio web interface."""
    return HTMLResponse(content=V2_HTML)
