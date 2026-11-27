# -*- coding: utf-8 -*-
"""
Генератор Word-документа с описанием работы 09MyQuoter.py.

Запуск:    python 09Text_Word.py
Результат: 09MyQuoter_Описание.docx (рядом со скриптом)

Документ описывает актуальную версию котировщика, включая лимит
гарантийного обеспечения (GM), включённые по умолчанию галки Th/Sp
и предложения по дальнейшему развитию, в том числе стратегию «зигзаг»
и интеграцию с внешним дельта/вега-хеджером Option-Lab Trade.
"""
import os
from datetime import date

from docx import Document
from docx.shared import Pt, RGBColor, Cm
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.enum.style import WD_STYLE_TYPE
from docx.oxml.ns import qn
from docx.oxml import OxmlElement


def set_style_font(style, name='Times New Roman', size=11, bold=False, color=None):
    style.font.name = name
    style.font.size = Pt(size)
    style.font.bold = bold
    if color:
        style.font.color.rgb = color
    rpr = style.element.get_or_add_rPr()
    rfonts = rpr.find(qn('w:rFonts'))
    if rfonts is None:
        rfonts = OxmlElement('w:rFonts')
        rpr.append(rfonts)
    rfonts.set(qn('w:ascii'), name)
    rfonts.set(qn('w:hAnsi'), name)
    rfonts.set(qn('w:cs'), name)


def add_heading(doc, text, level=1):
    h = doc.add_heading(text, level=level)
    for run in h.runs:
        run.font.name = 'Times New Roman'
        run.font.color.rgb = RGBColor(0x1F, 0x3A, 0x5F)
    return h


def add_para(doc, text, bold=False, italic=False, size=11, align=None, space_after=6):
    p = doc.add_paragraph()
    run = p.add_run(text)
    run.font.name = 'Times New Roman'
    run.font.size = Pt(size)
    run.bold = bold
    run.italic = italic
    if align is not None:
        p.alignment = align
    p.paragraph_format.space_after = Pt(space_after)
    return p


def add_bullet(doc, text, level=0):
    p = doc.add_paragraph(text, style='List Bullet' if level == 0 else 'List Bullet 2')
    for run in p.runs:
        run.font.name = 'Times New Roman'
        run.font.size = Pt(11)
    return p


def add_numbered(doc, text):
    p = doc.add_paragraph(text, style='List Number')
    for run in p.runs:
        run.font.name = 'Times New Roman'
        run.font.size = Pt(11)
    return p


def add_code_block(doc, text):
    p = doc.add_paragraph()
    run = p.add_run(text)
    run.font.name = 'Consolas'
    run.font.size = Pt(9)
    p.paragraph_format.left_indent = Cm(0.5)
    p.paragraph_format.space_after = Pt(4)
    # лёгкая заливка
    pPr = p._p.get_or_add_pPr()
    shd = OxmlElement('w:shd')
    shd.set(qn('w:val'), 'clear')
    shd.set(qn('w:color'), 'auto')
    shd.set(qn('w:fill'), 'F2F2F2')
    pPr.append(shd)
    return p


def add_table(doc, headers, rows, font_size=10):
    """Простая таблица в сетке: заголовок жирным, текст Times New Roman."""
    table = doc.add_table(rows=1, cols=len(headers))
    table.style = 'Table Grid'
    for i, text in enumerate(headers):
        cell = table.rows[0].cells[i]
        cell.text = ''
        run = cell.paragraphs[0].add_run(text)
        run.bold = True
        run.font.name = 'Times New Roman'
        run.font.size = Pt(font_size)
    for row in rows:
        cells = table.add_row().cells
        for i, text in enumerate(row):
            cells[i].text = ''
            run = cells[i].paragraphs[0].add_run(text)
            run.font.name = 'Times New Roman'
            run.font.size = Pt(font_size)
    doc.add_paragraph()
    return table


def build_document():
    doc = Document()

    # Базовые стили
    set_style_font(doc.styles['Normal'], size=11)
    for lvl in range(1, 4):
        try:
            set_style_font(doc.styles[f'Heading {lvl}'], size=14 - lvl, bold=True)
        except KeyError:
            pass

    # Поля страницы
    for section in doc.sections:
        section.top_margin = Cm(2)
        section.bottom_margin = Cm(2)
        section.left_margin = Cm(2.5)
        section.right_margin = Cm(1.5)

    # ================= ТИТУЛ =================
    title = doc.add_paragraph()
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = title.add_run('ОПИСАНИЕ ПРОГРАММЫ КОТИРОВЩИКА\n09MyQuoter.py')
    r.font.name = 'Times New Roman'
    r.font.size = Pt(20)
    r.bold = True
    r.font.color.rgb = RGBColor(0x1F, 0x3A, 0x5F)

    sub = doc.add_paragraph()
    sub.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = sub.add_run('Автоматизированный котировщик опционной пары (Opener)\n'
                    'на FinamPy + FinLabPy + AlorPy\n'
                    f'документ сформирован {date.today().strftime("%d.%m.%Y")}')
    r.font.name = 'Times New Roman'
    r.font.size = Pt(12)
    r.italic = True

    doc.add_paragraph()

    # ================= 1. АННОТАЦИЯ =================
    add_heading(doc, '1. Краткая аннотация назначения программы', level=1)

    add_para(doc,
             '09MyQuoter.py — автоматизированный котировщик опционной пары (Opener) '
             'на срочном рынке MOEX. Программа одновременно котирует две ноги '
             '(опцион на продажу и опцион на покупку) лимитными заявками, цены '
             'которых рассчитываются в единицах подразумеваемой волатильности (IV). '
             'Прибыль пары фиксируется по построению: каждая нога котируется с '
             'профитом (в п.п. IV) относительно противоположной стороны стакана '
             'другой ноги, а встречная заявка выставляется по sec.target — '
             'встречной стороне стакана другой ноги, где предложение заведомо '
             'существует, поэтому вторая сделка исполняется мгновенно.')

    add_para(doc, 'Программа опирается на следующие компоненты:', bold=True)
    add_bullet(doc, 'FinamPy — рыночные данные (котировки, заявки, сделки, портфель) '
                    'и выставление/снятие лимитных заявок.')
    add_bullet(doc, 'AlorPy — справочные данные по опционам (страйк, тип, экспирация, '
                    'теоретическая цена, волатильность).')
    add_bullet(doc, 'FinLabPy.Schedule.MOEX — расписание торгов срочного рынка.')
    add_bullet(doc, 'moex_api — данные MOEX ISS (доска опционов, экспирации).')

    add_para(doc,
             'Поддержаны частичные исполнения, реквот вслед за рынком, три режима '
             'торговли (Open / Close / Auto), предустановка переворота по реальной '
             'Difference position, поджатие таргет-цен в Auto, звуковые сигналы, '
             'светодиодная индикация состояния и текстовая панель предрасчёта. '
             'Графический интерфейс — tkinter. Расчёт цен опционов — Блэк–Шоулз, '
             'расчёт IV по цене — метод Ньютона (общий солвер с ветвлениями для '
             'call/put).')

    add_para(doc,
             'В версии с лимитом GM добавлен контроль гарантийного обеспечения: '
             'оператор задаёт предельный GM в процентах (спинбокс «GM,%:» на одной '
             'линии с числом циклов, по умолчанию 50%). При превышении лимита '
             'запрещается выставление заявок, которые увеличивают абсолютное '
             'значение позиции по опциону; разрешаются только заявки, сокращающие '
             'позицию. Каждый запрет сопровождается уведомлением в окне сообщений. '
             'Галки Th и Sp при запуске включены по умолчанию для обоих режимов '
             '(Open и Close).')

    # ================= 2. ЛОГИКА ИСПОЛНЕНИЯ =================
    add_heading(doc, '2. Полное описание последовательности логики исполнения '
                     'с момента запуска', level=1)

    add_heading(doc, '2.1. Этап инициализации модуля (до создания GUI)', level=2)
    add_numbered(doc, 'Защита памяти OpenBLAS/OpenMP: переменные окружения '
                      'OPENBLAS_NUM_THREADS=1 и OMP_NUM_THREADS=1 устанавливаются '
                      'через os.environ.setdefault ДО импорта numpy/pandas/scipy. '
                      'Иначе каждый процесс numpy резервирует буфер под все '
                      'логические ядра (~32 МБ на ядро), и при запуске нескольких '
                      'экземпляров котировщика очередной падает с ошибкой '
                      'аллокации памяти.')
    add_numbered(doc, 'Настройка логирования (файл <имя_скрипта>.log, например '
                      '09MyQuoter.log), определение имён: filename — имя файла без '
                      'расширения (используется в client_order_id и для распознавания '
                      '«своих» заявок в потоке), file_type — \'Quoter\'.')
    add_numbered(doc, 'Инициализация глобального состояния:')
    add_bullet(doc, 'данные: dataname_sell / dataname_buy (опционы ног), '
                    'subscriptions_dict (активные подписки Финам), options_data '
                    '(справка опционов от Алора), new_quotes / order_dict / '
                    'trade_dict (потоки Финам);', level=1)
    add_bullet(doc, 'параметры (меняются на ходу из GUI): expected_profit_open / '
                    '_close (профит режимов, п.п. IV), select_profit (Sel.profit '
                    'для предустановки переворота), lot_count (число циклов), '
                    'limit_gm (лимит гарантийного обеспечения, %), basket_size, '
                    'timeout, indent;', level=1)
    add_bullet(doc, 'флаги источников профита: theor_flag_open/_close, '
                    'spread_flag_open/_close (галки Th/Sp двух наборов, по умолчанию '
                    'True — включены при запуске) и их активные копии '
                    'theor_flag / spread_flag;', level=1)
    add_bullet(doc, 'состояния Diff-показателей: diff_theor_current, '
                    'diff_spread_current, diff_spread_last_valid, '
                    'diff_spread_frozen;', level=1)
    add_bullet(doc, 'режим: radio_mode (\'Open\'/\'Close\'/\'Auto\'), applied_mode '
                    '(фактически применённый движком режим, None = Waiting/не '
                    'применялся), legs_swapped (перестановка ног для Close);', level=1)
    add_bullet(doc, 'движок: running, trade_counter (счётчик исполненных пар), '
                    'engine, msg_queue (очередь сообщений из торгового потока в '
                    'GUI-поток).', level=1)
    add_numbered(doc, 'Уникальные client_order_id (next_client_order_id): имя файла '
                      '(до 10 символов) + младшие 32 бита времени в мс (8 hex) + '
                      'счётчик (2 цифры) — итог не длиннее 20 символов (ограничение '
                      'Финам). Префикс по имени файла используется, чтобы отличать '
                      'СВОИ заявки от чужих в order_dict.')
    add_numbered(doc, 'Подготовка каталога CSV сделок: '
                      'data/Finam/Finam_Stream_Trades_ALL.csv — история сделок '
                      'ведётся ВНЕШНЕЙ программой; котировщик только читает её и '
                      'дополняет сделками из потока (кэш _trades_df_cache + '
                      '_stream_trades).')

    add_heading(doc, '2.2. Этап модульного уровня (выполняется при импорте файла)', level=2)
    add_numbered(doc, 'schedule = Futures() — расписание торгов срочного рынка.')
    add_numbered(doc, 'fp_provider = FinamPy(), ap_provider = AlorPy() — подключения.')
    add_numbered(doc, 'Подписки на события Финам: on_quote -> _on_new_quotes, '
                      'on_order -> _on_order, on_trade -> _on_trade.')
    add_numbered(doc, 'Запуск потоков: subscribe_orders_thread (стрим заявок), '
                      'subscribe_trades_thread (стрим сделок), '
                      'subscribe_account_thread (портфель; данные в _account_data[0]: '
                      'позиции, кэш, ГО, нереализованный профит).')
    add_numbered(doc, 'refresh_trades() — первичное чтение CSV в кэш.')
    add_numbered(doc, 'sleep(5) — ожидание установления подключений.')

    add_heading(doc, '2.3. Запуск GUI', level=2)
    add_para(doc, 'if __name__ == \'__main__\': app = App(); app_instance = app; '
                  'app.root.mainloop().')
    add_para(doc,
             'App — единственный объект tkinter. Все обращения из торгового потока '
             'к GUI идут ТОЛЬКО через msg_queue (типы сообщений: \'msg\', \'led\', '
             '\'status\', \'panel\', \'counter\', \'profit\', \'mode\') — tkinter '
             'не потокобезопасен.')
    add_para(doc, 'Три таймера GUI (root.after):', bold=True)
    add_bullet(doc, '_poll_messages, каждые 100 мс — выкачивает msg_queue: '
                    'сообщения в лог, светодиод, статус, панель, счётчик, значение '
                    'Profit, метка режима;')
    add_bullet(doc, '_schedule_preview, каждые 2000 мс — предрасчёт preview_targets '
                    'и опрос сигнала Auto (check_auto_signal) при запущенном '
                    'движке; при остановленном — предрасчёт обновляет '
                    'Diff.theor/Diff.spread в GUI;')
    add_bullet(doc, '_refresh_csv, каждые TRADES_REFRESH_MS (15 с) — перечитывание '
                    'CSV сделок.')

    add_heading(doc, '2.4. Выбор инструментов (колбэки GUI)', level=2)
    add_bullet(doc, 'on_base_asset_change: смена базового актива (например RIZ6) -> '
                    'подписка на фьючерс (SPBFUT) и получение списка экспираций '
                    '(get_option_expirations); заполняется combobox экспираций. '
                    'Загрузка доски опционов серии (get_option_board из moex_api) и '
                    'списков sell_tickers_call / sell_tickers_put выполняется в '
                    'on_expiration_date_change, а справка Алора '
                    '(get_option_data_alor) — при выборе конкретной ноги в '
                    'selected_sell / selected_buy.')
    add_bullet(doc, 'on_expiration_date_change: смена экспирации — перезагрузка доски '
                    'опционов выбранной серии.')
    add_bullet(doc, 'on_instrument_changed: смена любого инструмента ноги — сброс '
                    'счётчика исполненных пар (новая торговая задача); в режиме '
                    'Close дополнительно пересчитывается число циклов по количеству '
                    'пар в портфеле. Подписки и надписи обновляются в '
                    'selected_sell / selected_buy и update_option_pos_labels.')
    add_bullet(doc, 'update_option_pos_labels: подписи «Опцион продажи/покупки» с '
                    'текущей позицией (positions_quantity по портфелю из стрима).')

    add_heading(doc, '2.5. Запуск движка', level=2)
    add_para(doc,
             'start_quoter: синхронизация активных флагов (toggle_theor по обоим '
             'наборам), чтение и применение числовых параметров GUI '
             '(selected_profit для Open/Close, selected_timeout, selected_indent, '
             'selected_basket_size, selected_lot_count, selected_limit_gm), '
             'создание QuoterEngine(build_legs()) и запуск отдельного потока '
             'Thread(target=engine.run). Режим (Open/Close/Auto) применяется '
             'таймером GUI через check_auto_signal -> set_mode. '
             'stop_quoter: running=False — циклы движка завершаются, cleanup '
             'снимает активные заявки.')

    add_heading(doc, '2.6. Торговый движок QuoterEngine.run() — внешний цикл', level=2)
    add_para(doc,
             'run() НЕ завершается при уходе в Waiting и при исчерпании циклов в '
             'Auto — он ждёт новую торговую задачу (это устраняет прежнюю '
             'деградацию «серый светодиод без заявок»).')
    add_para(doc, 'Последовательность каждой итерации:', bold=True)
    add_numbered(doc, 'auto_waiting() истинно (Auto, обе величины в промежуточной '
                      'зоне) -> wait_signal(): ожидание сработки сигнала.')
    add_numbered(doc, 'Auto, сигнал сработал, но GUI ещё не применил режим '
                      '(applied_mode is None, опрос GUI раз в 2 с) -> '
                      'refresh_signal_values() + sleep(0.2): торговать ногами '
                      'прошлого режима нельзя.')
    add_numbered(doc, 'counter >= lot_count: вне Auto — break (задача исполнена); '
                      'в Auto — idle_auto(): ожидание смены сигнала/числа циклов.')
    add_numbered(doc, 'Иначе run_pair():')
    add_bullet(doc, 'сброс состояния ног; сброс last_pair_profit/last_pair_mode;', level=1)
    add_bullet(doc, 'цикл фазы 1: auto_waiting() -> cleanup + wait_signal, return '
                    'False; вне сессии (session_active) -> cleanup, пауза timeout, '
                    'ожидание; compute_targets() -> если расчёт удался: emit_panel '
                    '(панель), сохранение last_pair_profit (Diff.select) и '
                    'last_pair_mode, maintain_leg(\'sell\') и maintain_leg(\'buy\') '
                    '— постановка/реквот заявок с учётом indent. Перед фактическим '
                    'PlaceOrder выполняется gm_blocks_order: при GM выше лимита '
                    'заявка, увеличивающая абсолютную позицию опциона, не '
                    'выставляется;', level=1)
    add_bullet(doc, 'БЫСТРЫЙ опрос исполнений с шагом poll_step = 0.1 с внутри '
                    'интервала timeout (переквот — раз в timeout, обнаружение '
                    'сделки — каждые 0.1 с, чтобы встречная заявка ушла в стакан, '
                    'пока встречное предложение ещё стоит в книге): обе ноги '
                    'исполнены -> return True; одна исполнена -> run_balance(qty) '
                    '(фаза 2);', level=1)
    add_bullet(doc, 'фаза 2 run_balance: встречная заявка на разницу исполненных '
                    'лотов по sec.target (покупка по ask встречной ноги, продажа по '
                    'bid) с переквотом вслед за стаканом; учёт pending (остатка уже '
                    'стоящей заявки) не позволяет дублировать объём; приём '
                    '«потерянной» заявки; завершение, когда обе ноги исполнены. '
                    'Перед постановкой встречной заявки также вызывается '
                    'gm_blocks_order (см. раздел 3.6);', level=1)
    add_numbered(doc, 'done=True: counter += 1, обновление счётчика в GUI, сообщение '
                      '«Пара N из M исполнена», звук play_pair_signal.')
    add_numbered(doc, 'ПОДЖАТИЕ таргет-цен (только Auto): '
                      'tighten_auto_profit(last_pair_profit, last_pair_mode) — '
                      'Profit open опускается до фактического Profit сделки, если '
                      'текущий выше; Profit close поднимается, если ниже. Так '
                      'следующая пара котируется по лучшим ценам. Результат '
                      'публикуется в GUI (\'profit\').')
    add_numbered(doc, 'sleep(timeout) — пауза между парами; следующая итерация '
                      'внешнего цикла.')
    add_numbered(doc, 'finally: finish() — cleanup + светодиод серый + статус Stopped.')

    add_heading(doc, '2.7. Расчётное ядро — compute_targets', level=2)
    add_bullet(doc, 'm_sell/m_buy = leg_market(…) — (ask, bid, ask_iv, bid_iv, '
                    'theor_iv) обеих ног; при отсутствии котировок (нет любой '
                    'стороны) — None, итерация пропускается.')
    add_bullet(doc, 'off_sell/off_buy = initial_offset(…): оффсеты в п.п. IV по '
                    'правилу выбора effective_profit (см. раздел 3).')
    add_bullet(doc, 'tiv_sell = ask_iv_buy + off_sell (продажа котируется от ask '
                    'покупаемой ноги), tiv_buy = bid_iv_sell + off_buy (покупка — '
                    'от bid продаваемой).')
    add_bullet(doc, 'sec_target_sell = ask_buy; sec_target_buy = bid_sell — '
                    'встречные цены фазы 2.')
    add_bullet(doc, 'diff_theor = diff_iv(theor_iv_sell, theor_iv_buy, …) — из IV '
                    '«дальней» ноги (больше страйк; при равных — старше серия) '
                    'вычитается IV «ближней»; записывается в diff_theor_current '
                    'для сигнала Auto.')
    add_bullet(doc, 'diff_spread, frozen = update_diff_spread(m_sell, m_buy, '
                    'self.legs) — разница IV середин спреда с детекцией '
                    '«заражения» (своя живая заявка на best ask/bid ноги): при '
                    'заражении значение невалидно, отдаётся последнее валидное '
                    '(заморозка).')
    add_bullet(doc, 'diff_select = effective_profit(diff_theor, diff_spread) — '
                    'реально применяемый профит.')
    add_bullet(doc, 'tp_sell/tp_buy = round_step(option_price(S, tiv/100, K, T, r, '
                    'opt_type)) — целевые ЦЕНЫ из целевых IV по Блэку–Шоулзу с '
                    'округлением к шагу цены.')

    add_heading(doc, '2.8. Реквот ноги — maintain_leg', level=2)
    add_para(doc,
             'Решение по СОБСТВЕННОМУ учёту (leg[\'order_id\'], leg[\'price_old\']), '
             'а не по order_dict — иначе можно снять свежевыставленную заявку, пока '
             'событие по ней ещё в пути. Логика:')
    add_bullet(doc, 'исполнение проверяется ДО отмены (leg_filled);')
    add_bullet(doc, 'если целевая цена вне спреда (для продажи выше ask, для '
                    'покупки ниже bid) — снятие и ожидание (заявка с ценой вне '
                    'спреда не выставляется);')
    add_bullet(doc, 'цена не изменилась и объём совпал — ничего не делаем (\'keep\');')
    add_bullet(doc, 'цена изменилась — отмена и перевыставление (_requote);')
    add_bullet(doc, '«приём потерянной заявки»: своей нет, а в order_dict есть '
                    'активная наша заявка (по symbol+side, client_order_id с '
                    'префиксом filename) — она принимается на учёт;')
    add_bullet(doc, 'иначе выставление новой заявки.')
    add_para(doc,
             '_requote ограничивает объём остатком до целевого qty: исполненная '
             'ранее часть не дублируется; при отказе PlaceOrder — красный '
             'светодиод и сообщение. Перед PlaceOrder вызывается gm_blocks_order '
             '(см. 3.6): при превышенном GM заявка на увеличение абсолютной '
             'позиции не выставляется, реквот пропускается до следующей итерации.')

    # ================= 3. РЕЖИМЫ =================
    add_heading(doc, '3. Особенности работы в каждом режиме', level=1)

    add_heading(doc, '3.0. Общее для всех режимов — правило effective_profit '
                     '(Diff.select)', level=2)
    add_para(doc,
             'Галки Th и Sp НЕЗАВИСИМЫ (в любом сочетании): Th добавляет в выборку '
             'Diff.theor, Sp — Diff.spread (при «заражении» середины — последнее '
             'валидное; недоступное значение в выборку не попадает). В Open '
             'берётся НАИМЕНЬШЕЕ из выборки (Профит, Th, Sp) — агрессивнейший '
             'профит; в Close — НАИБОЛЬШЕЕ; Waiting — сырой Профит. Активные '
             'значения берутся из набора действующего режима: applied_mode / '
             'expected_profit / theor_flag / spread_flag; предрасчёт передаёт их '
             'явно из набора выбранного режима (sel_* в _preview_targets_impl). '
             'При запуске программы галки Th и Sp включены по умолчанию для обоих '
             'наборов (Open и Close): theor_flag_open/theor_flag_close = True, '
             'spread_flag_open/spread_flag_close = True.')

    add_heading(doc, '3.1. Режим Open (открытие позиций)', level=2)
    add_bullet(doc, 'Профит open из Spinbox; применяется набор флагов Th/Sp строки Open.')
    add_bullet(doc, 'Число циклов по умолчанию 1 (при ручном переключении).')
    add_bullet(doc, 'Ноги в исходном положении; при переходе из Close — возврат '
                    '(swap_legs), legs_swapped=False.')
    add_bullet(doc, 'Diff.select = min выборки.')

    add_heading(doc, '3.2. Режим Close (закрытие позиций — переворот)', level=2)
    add_bullet(doc, 'Профит close из Spinbox; набор флагов строки Close.')
    add_bullet(doc, 'При переходе Open -> Close: swap_legs — опционы '
                    'продажи/покупки меняются местами (со всеми подписками, типами '
                    'Call/Put радиокнопок, комбобоксами), legs_swapped=True; тип '
                    'опциона берётся у самого инструмента '
                    '(option_type_by_dataname), а не у прежнего положения '
                    'радиокнопки.')
    add_bullet(doc, 'Число циклов по умолчанию default_lot_count_close(): минимум '
                    'абсолютных позиций двух ног (сколько полных пар можно закрыть).')
    add_bullet(doc, 'Diff.select = max выборки.')
    add_bullet(doc, 'При смене режима: счётчик «Пар исполнено» обнуляется (новая '
                    'торговая задача), cleanup активного движка, пересборка ног '
                    '(engine.legs = build_legs()).')
    add_bullet(doc, 'ПОРЯДОК ОПЕРАЦИЙ в set_mode критичен: applied_mode '
                    'публикуется ПОСЛЕДНИМ (после сброса счётчика и пересборки '
                    'ног) — это флаг готовности для wait_signal; иначе движок '
                    'успевает начать пару со старыми ногами/счётчиком и молча '
                    'завершается.')

    add_heading(doc, '3.3. Режим Auto', level=2)
    add_bullet(doc, 'Сигнал (auto_signal_mode) вычисляется из Diff.theor И '
                    'Diff.spread против Profit open/close из Spinbox: хотя бы одна '
                    'доступная величина <= Profit open -> Open; иначе хотя бы одна '
                    '>= Profit close -> Close; обе в промежуточной зоне -> None = '
                    'Waiting. Недоступная величина (None или «заражённая» без '
                    'истории) исключается — работает другая; если недоступны обе — '
                    'движок ждёт. Конфликт зон разрешается в пользу Open (порядок '
                    'условий в постановке задачи).')
    add_bullet(doc, 'Галки Th/Sp на СИГНАЛ не влияют (в сигнале участвуют обе '
                    'величины всегда); они управляют только выбором значения для '
                    'таргет-цен.')
    add_bullet(doc, 'Waiting: жёлтый светодиод, заявки не выставляются, движок жив '
                    '(не завершается). refresh_signal_values() на каждой итерации '
                    'обновляет Diff.theor и Diff.spread — иначе сигнал застыл бы '
                    'на момент ухода в Waiting и условие никогда не сработало бы '
                    '(compute_targets в Waiting не вызывается, а предрасчёт GUI '
                    'обновляет значения только при остановленном движке). Заявок в '
                    'Waiting нет — «заражение» невозможно, last_valid пополняется.')
    add_bullet(doc, 'Сработка сигнала: GUI (check_auto_signal, опрос раз в 2 с) '
                    'вызывает set_mode(effective_mode(app)): применяет Open/Close '
                    'со всеми операциями (перестановка ног для Close, сброс '
                    'счётчика, пересборка ног). В Auto число циклов, выбранное '
                    'оператором, СОХРАНЯЕТСЯ (не сбрасывается в 1 при возврате в '
                    'Open).')
    add_bullet(doc, 'Звук play_auto_signal — движок сам переключился в новый режим.')
    add_bullet(doc, 'Исчерпание циклов: idle_auto() — движок остаётся жив, ждёт '
                    'смены сигнала; при смене применённого режима счётчик обнулится '
                    'и циклы продолжатся.')
    add_bullet(doc, 'Поджатие таргет-цен: tighten_auto_profit после каждой успешной '
                    'пары (см. 2.6, п.6).')

    add_heading(doc, '3.4. Предустановка переворота (apply_reversal_preset)', level=2)
    add_para(doc,
             'По реальной Difference position (разница IV открытых позиций, только '
             'когда по обеим ногам есть позиции и IV открытия рассчитаны): в Open '
             'заранее задаётся Profit close = Diff.pos + Sel.profit, в Close — '
             'Profit open = Diff.pos - Sel.profit. Пересчитывается при каждом '
             'обновлении Difference position и заменяет Profit противоположного '
             'режима, который будет использован при перевороте ног. Значение '
             'пишется и в Spinbox.')

    add_heading(doc, '3.5. Общая индикация', level=2)
    add_para(doc,
             'Светодиод: серый — остановлен; жёлтый — работает без заявок '
             '(Waiting, вне спреда, снятие, ожидание); светло-зелёный — '
             'заявки/встречная заявка стоят; красный — отказ выставления заявки. '
             'Строка режима — действующий Open/Close/Waiting. Вне торговой сессии: '
             'заявки сняты, движок ждёт открытия; run() при старте вне сессии ждёт '
             'до 10 попыток (wait_session), после — finish().')

    add_heading(doc, '3.6. Лимит гарантийного обеспечения (GM)', level=2)
    add_para(doc,
             'Спинбокс «GM,%:» расположен в одной строке с числом циклов; значение '
             'по умолчанию 50, диапазон 1…100, шаг 1. Переменная limit_gm хранит '
             'действующий лимит. При применении значения (стрелки спинбокса, Enter, '
             'FocusOut, нажатие «Старт») в окно сообщений выводится и лимит, и '
             'фактический GM, например: «Лимит GM: 44% (факт 37.2%)».')
    add_para(doc, 'Фактический GM вычисляется функцией current_gm() из хранилища '
                  '_account_data[0], обновляемого стримом _on_account_info:',
             bold=True)
    add_code_block(doc,
                   "data = _account_data[0]\n"
                   "equity = data.get('equity') or 0.0\n"
                   "margin = data.get('margin') or {}\n"
                   "cash_rub = (data.get('cash') or {}).get('RUB') or {}\n"
                   "gm = cash_rub.get('GM')\n"
                   "if gm is None:\n"
                   "    go = margin.get('money_reserved') or margin.get('maintenance_margin') or 0.0\n"
                   "    gm = (go / equity) * 100 if equity else 0.0")
    add_para(doc,
             'Для FORTS при наличии готового процента используется cash[\'RUB\'][\'GM\']; '
             'иначе ГО (money_reserved или maintenance_margin) относится к Equity. '
             'При отсутствии данных (equity = 0) GM считается нулевым, ограничение '
             'не срабатывает.')
    add_para(doc, 'Правило запрета (gm_blocks_order):', bold=True)
    add_bullet(doc, 'если GM не превышает limit_gm — заявка разрешена без '
                    'дополнительных условий;')
    add_bullet(doc, 'если GM > limit_gm — заявка разрешается только тогда, когда '
                    'она сокращает абсолютное значение позиции по опциону: для BUY '
                    'новая позиция pos + qty, для SELL pos − qty, проверка '
                    'abs(pos ± qty) <= abs(pos);')
    add_bullet(doc, 'заявка, увеличивающая абсолютную позицию, не выставляется; в '
                    'окно сообщений пишется причина: «Заявка BUY <тикер> xN '
                    'запрещена: GM X% выше лимита Y% — разрешены только заявки, '
                    'сокращающие абсолютное значение позиции»;')
    add_bullet(doc, 'уведомление повторяется не чаще одного раза в 5 секунд на '
                    'каждый опцион (GM_BLOCK_NOTICE_INTERVAL), чтобы частый опрос '
                    'фаз не забивал лог;')
    add_bullet(doc, 'проверка встроена в обе точки фактической постановки заявок: '
                    '_requote (фаза 1, обе котируемые ноги) и run_balance (фаза 2, '
                    'встречная заявка); уже стоящие заявки проверкой не '
                    'затрагиваются.')
    add_para(doc,
             'Практическое следствие: при превышенном GM в режиме Open новые пары '
             'не открываются (позиция росла бы от нуля), а в режиме Close заявки на '
             'сокращение существующих позиций продолжают выставляться.')

    # ================= 4. ФУНКЦИИ =================
    add_heading(doc, '4. Краткое описание назначения каждой функции', level=1)

    add_heading(doc, '4.1. Служебные', level=2)
    add_bullet(doc, 'next_client_order_id — уникальный client_order_id не длиннее '
                    '20 символов.')
    add_bullet(doc, 'utc_to_msk_datetime — перевод времени UTC в московское.')

    add_heading(doc, '4.2. Обработчики стримов Finam', level=2)
    add_bullet(doc, '_on_account_info — парсинг портфеля: кэш, ГО (FORTS/MC/MCT), '
                    'позиции (количество, средняя цена, нереализованный профит) в '
                    '_account_data[0].')
    add_bullet(doc, '_to_float — числовое поле proto-Decimal (строка) -> float, '
                    'пустое -> 0.0.')
    add_bullet(doc, '_side_name / _status_name — человекочитаемые '
                    'направление/статус заявки.')
    add_bullet(doc, '_on_order — обновление order_dict по symbol; лог СВОИХ заявок '
                    '(по префиксу client_order_id) только в активных статусах и '
                    'терминальных после активных (дедуп лога _own_orders_seen; '
                    'стартовый пул старых заявок в лог не попадает).')
    add_bullet(doc, '_on_trade — накопительная запись сделок по заявке: дедуп по '
                    'trade_id (переподключения стрима дублируют сделки), накопление '
                    'filled_qty, средневзвешенной цены; _register_trade — в кэш '
                    'активных сделок.')
    add_bullet(doc, 'fill_info — (объём, средняя цена) по заявке; объём — из '
                    'order_dict (executed_quantity, авторитетный источник: стрим '
                    'сделок может терять события), цена — из накопленных сделок, '
                    'иначе лимитная цена заявки.')
    add_bullet(doc, 'order_dict_order — заявка из order_dict по order_id.')

    add_heading(doc, '4.3. Подписки на котировки', level=2)
    add_bullet(doc, '_on_new_quotes — инкрементальное обновление new_quotes: пустые '
                    'поля (0/None) не затирают предыдущие значения (частичный тик '
                    'не обнуляет last_price); от Алора/Финама приходят ask, bid, '
                    'implied_volatility, theoretical_price, last_price.')
    add_bullet(doc, 'subscribe_instrument / unsubscribe_instrument / unsubscribe_all '
                    '— управление подписками по symbol; в subscriptions_dict '
                    'хранятся ticker, mic, поток подписки и его имя. '
                    'unsubscribe_instrument удаляет запись, фактическую отписку у '
                    'провайдера см. 5.5.')

    add_heading(doc, '4.4. Данные опционов и расчёт IV', level=2)
    add_bullet(doc, 'get_option_data_alor — справка опциона из Алора в options_data.')
    add_bullet(doc, '_parse_expiration — парсинг endExpiration (доли секунды '
                    'обрезаются до 6 знаков под isoformat).')
    add_bullet(doc, 'get_option_data_for_calc_price — (S, K, T, opt_type) для '
                    'Блэка–Шоулза; S — цена базового фьючерса из потока Финам.')
    add_bullet(doc, 'option_price — цена опциона по Блэку–Шоулзу (r = 0).')
    add_bullet(doc, '_newton_vol — IV общим солвером (Ньютон от стартового '
                    'приближения); newton_vol_call / newton_vol_put — обёртки с '
                    'ветвлениями по типу.')
    add_bullet(doc, 'round_step — округление цены вниз к шагу цены.')
    add_bullet(doc, '_expiration_of — datetime экспирации или None.')
    add_bullet(doc, 'diff_iv — разница IV в п.п.: «дальняя» нога (больше страйк, '
                    'при равных — старше серия) минус «ближняя».')
    add_bullet(doc, 'leg_mid_iv — IV середины спреда ноги: среднее IV сторон ask/bid.')
    add_bullet(doc, 'update_diff_spread — Diff.spread с детекцией «заражения» (своя '
                    'живая заявка на best ask/bid) и заморозкой на последнее '
                    'валидное; store=False — не пополнять last_valid (для '
                    'initial_offset и предрасчёта, чья середина может быть '
                    'заражена).')
    add_bullet(doc, 'opt_type_of / sign_of — тип опциона и знак оффсета (CALL +1, '
                    'PUT -1).')
    add_bullet(doc, '_sigma_of — рабочая IV: из потока Финам '
                    '(implied_volatility), иначе из Алора (volatility).')
    add_bullet(doc, 'leg_market — (ask, bid, ask_iv, bid_iv, theor_iv) по ноге или '
                    'None, если котировок нет (нет любой из сторон ask/bid). IV '
                    'сторон считаются методом Ньютона; theor_iv — сначала биржевая '
                    'implied_volatility из потока, fallback — Ньютон от '
                    'теоретической цены Финама, затем от theorPrice Алора '
                    '(смешивание источников искажает Diff.theor).')
    add_bullet(doc, 'leg_iv — IV по цене сделки (Ньютон) или ValueError.')
    add_bullet(doc, 'positions_quantity — количество лотов позиции по тикеру (со '
                    'знаком).')
    add_bullet(doc, 'current_gm — текущий GM, %: из cash[\'RUB\'][\'GM\'] либо '
                    '(money_reserved / maintenance_margin) / equity * 100 по '
                    '_account_data[0].')

    add_heading(doc, '4.5. Учёт сделок', level=2)
    add_bullet(doc, 'class Entry / class FIFO — инвентарь позиций FIFO: входы '
                    'закрывают противоположные записи, остаётся агрегат; открытие '
                    'фиксируется по IV.')
    add_bullet(doc, '_normalize_trades_df / refresh_trades / get_trades_df / '
                    'get_trades_all_df — кэш активных сделок: CSV (ведётся внешней '
                    'программой) + свежие сделки из потока; полное чтение истории — '
                    'тем же источником. refresh_trades вызывается при запуске и по '
                    'таймеру GUI (раз в 15 с), а не на каждую сделку.')
    add_bullet(doc, 'open_iv_safe — IV открытой позиции по опциону или 0, если '
                    'позиции нет.')
    add_bullet(doc, '_trade_datetime / _register_trade — время сделки формата CSV; '
                    'сделка из потока добавляется в _stream_trades (в CSV подхватит '
                    'плановое обновление кэша).')

    add_heading(doc, '4.6. Заявки и контроль GM', level=2)
    add_bullet(doc, 'place_order — лимитная заявка через Финам (PlaceOrder), '
                    'возвращает order_id.')
    add_bullet(doc, 'gm_blocks_order — предторговый контроль GM: True, если GM выше '
                    'limit_gm и заявка увеличивает абсолютную позицию (см. 3.6); '
                    'уведомление в окно сообщений с антиспамом 5 с на опцион.')
    add_bullet(doc, 'get_cancel_order — отмена заявки; отклонение отмены (уже '
                    'неактивна) — не ошибка учёта, лог уровня info.')
    add_bullet(doc, 'order_alive — True, если заявку ещё имеет смысл отменять '
                    '(активна или данных о ней нет — безопаснее пробовать).')
    add_bullet(doc, 'active_order — активная заявка по symbol+side '
                    '(NEW/PARTIALLY_FILLED/...).')
    add_bullet(doc, 'cancel_active — отмена активной заявки.')

    add_heading(doc, '4.7. Движок и правила профита', level=2)
    add_bullet(doc, 'build_legs — словарь ног {\'sell\': {...}, \'buy\': {...}} '
                    '(доступ по ключам, НЕ распаковывать словарь).')
    add_bullet(doc, 'effective_profit — правило выбора профита (см. раздел 3).')
    add_bullet(doc, 'initial_offset — оффсеты в п.п. IV с применением правила; при '
                    'недоступности котировок — sign * profit (фолбэк на Профит).')
    add_bullet(doc, 'tighten_auto_profit — поджатие Profit open/close к фактическому '
                    'Profit последней успешной пары (только Auto).')

    add_heading(doc, '4.8. QuoterEngine — торговый движок (поток)', level=2)
    add_bullet(doc, 'say / set_led / set_status — сообщение/светодиод/статус через '
                    'msg_queue.')
    add_bullet(doc, 'session_active — активна ли торговая сессия (расписание MOEX).')
    add_bullet(doc, 'wait_session — ожидание начала сессии (до 10 попыток по 3 с).')
    add_bullet(doc, 'refresh_signal_values — обновление Diff.theor/Diff.spread вне '
                    'торговых фаз (обязательно для сигнала Auto в Waiting).')
    add_bullet(doc, 'wait_signal — ожидание выхода из промежуточной зоны Auto; после '
                    'сработки ждёт применения режима GUI (applied_mode), если сигнал '
                    'вернулся в Waiting — возвращается, а не начинает пару вслепую.')
    add_bullet(doc, 'idle_auto — ожидание новой торговой задачи после исчерпания '
                    'циклов.')
    add_bullet(doc, 'cleanup — снятие всех активных заявок движка, сброс состояния '
                    'ног.')
    add_bullet(doc, 'leg_filled — суммарное исполнение по всем заявкам ноги: (лоты, '
                    'средняя).')
    add_bullet(doc, 'log_new_trades — сообщения о новых сделках.')
    add_bullet(doc, 'compute_targets — расчётное ядро (см. 2.7).')
    add_bullet(doc, 'maintain_leg — реквот ноги (см. 2.8).')
    add_bullet(doc, '_requote — перевыставление заявки с ограничением объёма '
                    'остатком.')
    add_bullet(doc, 'cancel_leg — снятие заявки ноги со сбросом состояния.')
    add_bullet(doc, 'run — внешний цикл движка (см. 2.6).')
    add_bullet(doc, 'finish — cleanup + серый светодиод + Stopped.')
    add_bullet(doc, 'run_pair — фаза 1 (обе заявки, быстрый опрос, передача в '
                    'run_balance).')
    add_bullet(doc, 'run_balance — фаза 2 (встречная заявка по sec.target, переквот, '
                    'учёт pending, приём потерянной заявки).')
    add_bullet(doc, 'emit_panel — публикация состояния в панель GUI.')

    add_heading(doc, '4.9. GUI-логика (функции уровня модуля)', level=2)
    add_bullet(doc, 'on_base_asset_change / on_expiration_date_change — выбор '
                    'базового актива и экспирации; подписка на фьючерс, загрузка '
                    'списка экспираций и доски опционов (справка Алора по ноге — '
                    'при её выборе).')
    add_bullet(doc, 'get_option_type_sell / get_option_type_buy — типы опционов ног '
                    'из GUI.')
    add_bullet(doc, 'update_option_pos_labels — подписи с тикерами и позициями ног.')
    add_bullet(doc, 'on_instrument_changed — сброс счётчика пар при смене '
                    'инструмента.')
    add_bullet(doc, 'selected_sell / selected_buy — подписка на выбранный опцион ноги, '
                    'загрузка справки Алора, сброс счётчика и предрасчёт.')
    add_bullet(doc, 'toggle_flags — единственная действующая реализация (дубликата '
                    'больше нет): независимые галки Th/Sp применяются к набору '
                    'Open/Close, активные флаги синхронизируются, если набор '
                    'принадлежит действующему режиму.')
    add_bullet(doc, 'preview_targets / _preview_targets_impl — предрасчёт без '
                    'выставления заявок: sel-набор режима (радиокнопка; в Auto — '
                    'применённый сигнал, до первой сработки — текущий сигнал, иначе '
                    'Waiting), оффсеты, таргеты (с учётом indent, как в '
                    'maintain_leg), Diff-показатели; печать диагностики (Режим, '
                    'Профит, флаги, IV сторон, Diff.market, Difference pos) при '
                    'verbose.')
    add_bullet(doc, 'active_mode / effective_mode — выбранный радиокнопкой режим / '
                    'действующий режим (в Auto — по сигналу, None = Waiting).')
    add_bullet(doc, 'difference_position_real — Difference position по реальным '
                    'позициям и IV открытия; (None, False), если данных '
                    'недостаточно.')
    add_bullet(doc, 'apply_reversal_preset — предустановка переворота (см. 3.4).')
    add_bullet(doc, 'auto_spread_value — Diff.spread для сигнала: текущее или '
                    'последнее валидное.')
    add_bullet(doc, 'auto_signal_mode — сигнал Auto по двум величинам (см. 3.3).')
    add_bullet(doc, 'auto_waiting — True, если Auto и обе величины в промежуточной '
                    'зоне.')
    add_bullet(doc, 'selected_profit — применение значения поля Профит (Open/Close): '
                    'запись в глобальные параметры, нормализация текста (запятая '
                    'как разделитель, диапазон -20..20), вызов предрасчёта; при '
                    'посимвольном вводе (rewrite=False) поле не перезаписывается, '
                    'иначе точка затиралась бы.')
    add_bullet(doc, 'toggle_theor — синхронизация активных флагов с галками перед '
                    'стартом движка (лечит NameError из удалённой старой логики).')
    add_bullet(doc, 'option_type_by_dataname — тип опциона ноги по данным или '
                    'спискам доски.')
    add_bullet(doc, 'swap_legs — перестановка ног (см. 3.2).')
    add_bullet(doc, 'default_lot_count_close — число циклов Close: минимум '
                    'абсолютных позиций.')
    add_bullet(doc, 'set_trading_mode_label — метка действующего режима в строке '
                    'счётчика.')
    add_bullet(doc, 'set_mode — применение режима (см. 3.2, порядок операций '
                    'критичен).')
    add_bullet(doc, 'on_mode_change — переключение радиокнопки.')
    add_bullet(doc, 'check_auto_signal — опрос Auto из GUI раз в 2 с; в ручных '
                    'режимах применяет выбранный режим (no-op, если уже применён).')
    add_bullet(doc, 'selected_select_profit — применение Sel.profit.')
    add_bullet(doc, 'selected_lot_count / selected_limit_gm / selected_basket_size / '
                    'selected_timeout / selected_indent — применение числовых '
                    'параметров GUI. selected_limit_gm нормализует лимит к диапазону '
                    '1…100 и выводит сообщение «Лимит GM: N% (факт X%)».')
    add_bullet(doc, 'play_sound_file / play_auto_signal / play_pair_signal — звуковые '
                    'сигналы (.wav из папки скрипта, неблокирующе): смена режима '
                    'Auto, успешная пара.')

    add_heading(doc, '4.10. class App (GUI)', level=2)
    add_bullet(doc, '__init__ — построение окна: панель управления (базовый актив, '
                    'экспирация, типы и опционы ног, режим, профиты, Sel.profit, '
                    'число циклов и «GM,%:» одной строкой, объём, timeout, indent, '
                    'галки Th/Sp двух наборов включены по умолчанию, кнопка '
                    'Старт/Стоп, светодиод, счётчик «Пар исполнено», метка режима), '
                    'панель предрасчёта (SEL/BUY таргеты, Diff-показатели), '
                    'текстовое окно лога; запуск трёх таймеров.')
    add_bullet(doc, '_schedule_preview — периодический предрасчёт + опрос Auto.')
    add_bullet(doc, 'add_message — сообщение в лог (потокобезопасно через after).')
    add_bullet(doc, '_refresh_csv — периодическое перечитывание CSV.')
    add_bullet(doc, '_poll_messages — выкачивание msg_queue.')
    add_bullet(doc, 'start_quoter / stop_quoter / exit — старт (toggle_theor по '
                    'обоим наборам, применение числовых параметров, включая '
                    'limit_gm, QuoterEngine, отдельный поток), стоп (running=False), '
                    'выход (unsubscribe_all, уничтожение окна).')

    add_heading(doc, '4.11. Корневой уровень', level=2)
    add_bullet(doc, '(выполняется при импорте) — подписки, потоки Финам, '
                    'refresh_trades, sleep(5).')
    add_bullet(doc, 'if __name__ == \'__main__\' — создание App и mainloop.')

    # ================= 5. ОПТИМИЗАЦИЯ =================
    add_heading(doc, '5. Рекомендации по возможной оптимизации кода', level=1)

    add_para(doc, '5.1. Учитывать в контроле GM ещё не исполненные заявки.', bold=True)
    add_para(doc,
             'Сейчас gm_blocks_order сравнивает заявку с уже исполненной позицией из '
             '_account_data. Две заявки, выставленные до прихода отчёта об '
             'исполнении (обе ноги фазы 1 или переквот), могут по отдельности '
             'пройти проверку, хотя суммарно увеличат позицию сверх допустимого. '
             'Развитие: вести «плановую» позицию (исполненная + объём активных '
             'заявок) либо проверять пару целиком перед постановкой обеих ног; '
             'учитывать также зарезервированное под заявки ГО.')

    add_para(doc, '5.2. Деградация при неполном стакане.', bold=True)
    add_para(doc,
             'leg_market возвращает None, если отсутствует ЛЮБАЯ из сторон ask/bid '
             '— при пустой стороне стакана вся итерация пропускается. Возможное '
             'развитие: котирование от доступной стороны (согласованное правило '
             'для обеих ног), либо «залипание» последнего валидного стакана с '
             'явной пометкой в панели.')

    add_para(doc, '5.3. Кэширование IV Ньютона.', bold=True)
    add_para(doc,
             'leg_market пересчитывает IV обеих сторон на каждой итерации (движок '
             'раз в timeout + фазы 0.1 с в фазах, плюс предрасчёт GUI). Дешевле '
             'пересчитывать IV только при изменении цены (дедуп по цене) — '
             'Ньютоны по тем же ценам идентичны.')

    add_para(doc, '5.4. Потокобезопасность глобальных значений.', bold=True)
    add_para(doc,
             'new_quotes, order_dict, trade_dict, options_data, Diff-переменные и '
             'параметры читаются и пишутся из обработчиков стримов и торгового '
             'потока без блокировок. Для словарей это практически безопасно (GIL, '
             'атомарные операции), но составные проверки-затем-действия (например, '
             'leg_filled -> cancel) атомарности не имеют. При переносе на другой '
             'интерпретатор или асинхронный цикл — ввести Lock или копировать '
             'снапшоты.')

    add_para(doc, '5.5. Фактическая отписка от котировок.', bold=True)
    add_para(doc,
             'unsubscribe_instrument удаляет запись из subscriptions_dict, но не '
             'останавливает поток подписки Финам (в коде это отражено как отписка). '
             'При перестановках ног и смене инструментов стоит вызвать штатный '
             'метод отписки провайдера по symbol/guid и вести учёт запущенных '
             'потоков, иначе подписки и потоки копятся.')

    add_para(doc, '5.6. Ротация и объём лога.', bold=True)
    add_para(doc,
             '_on_order уже логирует только СВОИ заявки (по префиксу '
             'client_order_id) и дедуплицирует стартовый пул. Дальше полезно '
             'ограничить размер файла (RotatingFileHandler) и вынести подробные '
             'события сделок на уровень debug: длительная сессия иначе даёт '
             'многомегабайтные логи.')

    add_para(doc, '5.7. Опрос исполнений в фазах фиксированным шагом 0.1 с.', bold=True)
    add_para(doc,
             'Заменить на событийный (ожидание по условной переменной/очереди), '
             'пробуждаемый _on_trade/_on_order: меньше CPU и меньше задержка '
             'реакции.')

    add_para(doc, '5.8. SQL/CSV-кэш.', bold=True)
    add_para(doc,
             'refresh_trades перечитывает весь CSV по таймеру (15 с) и при старте; '
             'на каждую сделку файл уже не читается. При росте истории файл всё '
             'равно станет узким местом — хранить индекс последней прочитанной '
             'строки (инкрементальное чтение) или перейти на sqlite/parquet.')

    add_para(doc, '5.9. Модульные тесты чистых функций.', bold=True)
    add_para(doc,
             'diff_iv, effective_profit, initial_offset, auto_signal_mode, '
             'round_step, _parse_expiration, current_gm и gm_blocks_order легко '
             'тестируются без сети и GUI (последние две — на подменённом '
             '_account_data). Это профилактика уже случавшихся регрессий '
             '(«потерянные правки», рассинхронизация версий файла).')

    add_para(doc, '5.10. Разделение файла.', bold=True)
    add_para(doc,
             'Расчётное ядро (БШ/Ньютон), торговая логика и GUI вынести в модули — '
             'упростит тестирование и устранит конфликты глобальных имён (основной '
             'источник правок «не туда»).')

    add_para(doc, '5.11. Прозрачность контроля GM.', bold=True)
    add_para(doc,
             'Показывать фактический GM постоянно (в строке статуса/панели), а не '
             'только в момент изменения спинбокса; подсвечивать строку при '
             'приближении к лимиту (например, 90% лимита — жёлтый, превышение — '
             'красный). Добавить в лог эпизоды блокировки с временем, тикером, '
             'GM и объёмом — это основа для последующей настройки лимита.')

    add_para(doc, '5.12. Разрешение хеджирующих заявок.', bold=True)
    add_para(doc,
             'Текущее правило блокирует любую заявку, увеличивающую абсолютную '
             'позицию отдельного опциона, включая встречную ногу после исполнения '
             'первичной. На практике риск иногда ниже у парной позиции. '
             'Предложение: разрешать встречную заявку фазы 2, если она сокращает '
             'суммарный риск пары (нетто-позицию/декомпозицию по страйкам), либо '
             'считать лимит по совокупному абсолютному объёму опционов с '
             'атомарной проверкой пары.')

    # ================= 6. РАЗВИТИЕ =================
    add_heading(doc, '6. Направления дальнейшего развития возможностей программы', level=1)

    add_para(doc, '6.1. Резервный источник данных (fallback).', bold=True)
    add_para(doc,
             'Доска опционов MOEX ISS (optionboard.json) отдаёт страйк, тип, '
             'теорцену, волатильность, bid/offer, открытый интерес по ВСЕЙ серии '
             'одним запросом — полное замещение справки Алора при её отказе; тикеры '
             'ROPD несут суффикс \'B\', при маппинге отрезать. UNDERLYINGSETTLEPRICE '
             'блока asset — согласованная с кривой волатильности оценка базового '
             'фьючерса: можно использовать как S в расчётах (или для сверки с '
             'потоком Финам).')

    add_para(doc, '6.2. Контроль допустимых цен.', bold=True)
    add_para(doc,
             'Лимиты цены опциона биржа в API не публикует — они динамические '
             '(коридор вокруг теоретической цены при сдвинутых сценариях БА и '
             'волатильности). Грубая защита: сверка цены заявки с теоретической '
             '(SETTLEPRICE/theorPrice) — отклонять при отличии в разы. Точный '
             'коридор: параметры сдвига клирингового центра задать константами и '
             'считать обе границы через option_price.')

    add_para(doc, '6.3. Работа с неполным стаканом (см. 5.2) + валидация ширины '
                  'спреда IV стороны.', bold=True)
    add_para(doc,
             'При разрыве IV ask/bid одной ноги больше порога середина недостоверна '
             '(чужой «мусорный» выброс или замороженный стакан вне сессии) — '
             'замораживать Diff.spread на последнем валидном и логировать эпизод.')

    add_para(doc, '6.4. Денежный профит.', bold=True)
    add_para(doc,
             'Расчёт фактической прибыли пары в рублях с учётом комиссий, ГО и '
             'пункта стоимости (STEVETIME/шаг цены), запись в CSV истории сделок — '
             'база для статистики и отчётов.')

    add_para(doc, '6.5. Звуковые и внешние алерты.', bold=True)
    add_para(doc,
             'Помимо текущих .wav — Telegram/webhook уведомления о исполненных '
             'парах, ошибках, вне-сессионных событиях.')

    add_para(doc, '6.6. Дельта-нейтральность и внешний хедж.', bold=True)
    add_para(doc,
             'Дельта- и вега-хеджирование выполняет внешняя программа Option-Lab '
             'Trade (настраиваемый шаг рехеджа ±1, 2, … дельта, возможен вега-хедж). '
             'В котировщике не дублировать исполнение хеджа: его задача — показывать '
             'прогноз изменения дельты планируемой пары, агрегированные греки и '
             'координировать фазы, чтобы хеджер не перебалансировал портфель в '
             'момент исполнения пары.')

    add_para(doc, '6.7. Оптимизатор выбора пар.', bold=True)
    add_para(doc,
             'Автоподбор пар по ликвидности (VOLTODAY, OPENPOSITION, ширина спреда) '
             'и текущей Diff — сейчас выбор пары полностью ручной.')

    add_para(doc, '6.8. Персистентность состояния.', bold=True)
    add_para(doc,
             'Сохранение счётчика пар, Profit, флагов, limit_gm и статистики в '
             'JSON — переживание перезапуска без ручной настройки. Лимит GM особенно '
             'важно не потерять при аварийном перезапуске в волатильную сессию.')

    add_para(doc, '6.9. Визуализация.', bold=True)
    add_para(doc,
             'График Diff.theor/Diff.spread/Diff.select во времени (например, '
             'tkinter.Canvas или web-панель) — наглядная настройка порогов Profit '
             'open/close.')

    add_para(doc, '6.10. Продвинутое управление риском по GM.', bold=True)
    add_para(doc,
             'Развитие текущего лимита: прогноз ГО по заявке до её отправки (через '
             'параметры клиринга/option_price и сценарии сдвига БА), динамический '
             'лимит по времени сессии (жёстче перед клирингом), гистерезис '
             'снятия/возобновления котирования (чтобы не «дребезжать» на границе), '
             'стресс-тест портфеля при сдвиге БА и IV. Разрешение хеджирующих '
             'заявок, сокращающих суммарный риск пары, при превышенном GM.')

    add_para(doc, '6.11. Риск-отчёт и алерты по GM.', bold=True)
    add_para(doc,
             'Вести CSV/JSON-историю GM и блокировок (время, тикер, направление, '
             'объём, GM, лимит) и отправлять Telegram/webhook-алерт при превышении '
             'лимита. Это даёт статистику: как часто и на каких парах котировщик '
             'останавливался из-за ГО, и помогает калибровать limit_gm по стратегии.')

    add_para(doc, '6.12. Стратегическая рамка «зигзаг» и распределение ролей.',
             bold=True)
    add_para(doc,
             'Доходность «зигзага» состоит из двух частей: цикловой IV-спред, '
             'который котировщик фиксирует в момент сделки, и дельта/гамма-часть, '
             'зарабатываемая перебалансировками базового актива. Котировщик хорошо '
             'закрывает первую часть, но не должен пытаться делать вторую '
             'самостоятельно: два исполнителя на одном портфеле будут конкурировать '
             'заявками и расходиться в оценке позиции. Поэтому дельта- и вега-хедж '
             'остаются за Option-Lab Trade, а котировщик становится источником '
             'состояния пары, прогноза дельты и независимого контроля риска.')
    add_para(doc,
             'С моей точки зрения, распределённая архитектура правильна, но её '
             'слабое место — не расчёт греков, а синхронизация: пока две программы '
             'по-разному видят позицию и фазу пары, любая автоматизация хеджа лишь '
             'быстрее воспроизведёт расхождение. Ниже — направления развития с '
             'учётом этого приоритета.')
    add_para(doc, 'Ожидаемое качество работы по режимам рынка:', bold=True)
    add_table(doc,
              ['Режим рынка', 'Цикловая часть (IV-спред)',
               'Дельта/гамма-часть (Option-Lab)'],
              [['Боковик с частыми зигзагами',
                'Лучший режим: diff чаще выходит из промежуточной зоны, '
                'Open/Close чередуются',
                'Около нуля при гамма-нейтральной паре; при слабо '
                'гамма-отрицательной тета работает в плюс'],
               ['Устойчивый рост',
                'Diff смещается к call-ноге: Open реже, Close чаще; позиция может '
                '«залипнуть» перевёрнутой',
                'Слабо гамма-положительная конструкция зарабатывает на '
                'рехеджах вверх'],
               ['Устойчивое падение',
                'Зеркально: diff смещается к put-ноге',
                'Слабо гамма-положительная конструкция зарабатывает на '
                'рехеджах вниз'],
               ['Тренд с расширением IV',
                'Хуже: Open-профит тянется ниже, растёт риск серии отрицательных '
                'циклов',
                'Слабо гамма-отрицательная позиция — худшее сочетание: убыток и '
                'по циклам, и по хеджу']])
    add_para(doc,
             'Практический вывод: для заработка на опционных сделках оптимален '
             'боковой зигзаг при спокойной IV и гамма-нейтральной/слабо '
             'гамма-отрицательной конфигурации; для гамма-фарминга — тренд с '
             'растущей реализованной волатильностью и слабо гамма-положительная '
             'конфигурация. Сочетание «слабо гамма-отрицательная позиция + тренд с '
             'расширением IV» следует целенаправленно избегать.')

    add_para(doc, '6.13. Приоритет 1. Греки позиции и прогноз дельты пары.',
             bold=True)
    add_para(doc,
             'Данные для расчёта уже есть: страйк, тип и экспирация из справки '
             'Алора, цена базового актива из потока, ядро Блэка–Шоулза. Предлагается '
             'суммировать дельту, гамму, вегу и тету по всем позициям из '
             '_account_data[0][\'positions\'], выводить их на панель предрасчёта и '
             'отдельно показывать прогноз изменения дельты планируемой пары: '
             'дельта каждой ноги × знак × объём. Перед стартом оператор должен '
             'видеть, например: «пара сдвинет дельту на −1.4; при шаге рехеджа 1.0 '
             'Option-Lab выполнит 1–2 перебалансировки».')
    add_para(doc,
             'Греки в котировщике нужны не как дубль хеджера, а как независимый '
             'контроль и предупреждение: если после серии циклов позиция молча стала '
             'сильно гамма-отрицательной, это должно быть видно до, а не после '
             'убытка. Полезно также документировать знак гаммы для четырёх '
             'конфигураций пар, но не догмой, а расчётом: Call-Put/Put-Call на одном '
             'страйке близки к синтетике (гамма около нуля), Call-Call/Put-Put на '
             'разных страйках дают ненулевую гамму, знак и величина которой зависят '
             'от страйков, серий и текущей IV. Статическая таблица «конфигурация → '
             'знак гаммы» полезна как подсказка, но окончательное решение — по '
             'расчётным грекам.')

    add_para(doc, '6.14. Приоритет 2. Интеграция с Option-Lab Trade.', bold=True)
    add_para(doc,
             'Раз автодельта-хедж уже реализован сторонней программой, собственный '
             'модуль хеджирования не нужен. Вместо него требуются четыре '
             'интеграционных механизма.')
    add_bullet(doc, 'Флаг «пара активна»: в run_pair/run_balance котировщик '
                    'публикует в общий JSON (например, data/quoter_state.json) '
                    'состояние pair_active, ожидаемое изменение дельты, '
                    'планируемый объём и время; Option-Lab откладывает рехедж на '
                    'несколько секунд до завершения фазы 2. Запись делать атомарно '
                    '(временный файл + os.replace) и с heartbeat, а у хеджера '
                    'предусмотреть таймаут: если файл устарел, работать по '
                    'обычному расписанию. Это самая дешёвая и самая полезная '
                    'доработка; начинать стоит с неё.')
    add_bullet(doc, 'Сводный журнал сделок: сделки фьючерсов от Option-Lab попадают '
                    'только в QUIK-поток, поэтому Difference position и дельта '
                    'могут разойтись. Нужен единый журнал или регулярная сверка '
                    'Finam_Stream_Trades_ALL.csv и QUIK_Stream_Trades_ALL.csv. '
                    'Сверять по времени, инструменту, стороне, объёму и цене с '
                    'допуском: trade_id/order_num у разных брокеров могут не '
                    'совпадать. Это не косметика — от корректности журнала зависит '
                    'и Diff.pos, и дельта хеджера.')
    add_bullet(doc, 'Запас GM под фьючерсный хедж: каждая перебалансировка '
                    'увеличивает ГО, и котировщик может временно блокировать '
                    'Open-заявки скачком GM. Нужно либо держать limit_gm с запасом '
                    'на ГО одного-двух рехеджей, либо учитывать ожидаемое ГО '
                    'хеджера в проверке. Иначе возможны систематические паузы '
                    'котирования в активной серии.')
    add_bullet(doc, 'Согласование шага рехеджа и вега-хеджа: шаг ±1, 2, … дельта '
                    'следует выбирать по |гамме| и стоимости перебалансировки: '
                    'ожидаемый убыток от промедления (|гамма| × квадрат ожидаемого '
                    'движения) должен быть сопоставим со спредом фьючерса плюс '
                    'комиссия. При смене режима Open↔Close остаточная вега пары '
                    'меняет знак, поэтому вега-хеджер должен успевать '
                    'перестраиваться; если Option-Lab умеет ограничивать частоту, '
                    'это стоит использовать.')
    add_para(doc,
             'Моё мнение: начинать интеграцию нужно не с API и не с общей базы, а с '
             'атомарного файла состояния и сверки журналов. Это даёт 80% '
             'эффекта при малом риске и не требует менять торговое ядро.')

    add_para(doc, '6.15. Приоритет 3. IV против реализованной волатильности.',
             bold=True)
    add_para(doc,
             'Раз гамма-часть доходности теперь реально зарабатывается внешним '
             'хеджером, фильтр «IV покупаемой ноги дешева относительно '
             'реализованной волатильности» становится важнее. Реализованную '
             'волатильность можно оценивать по уже подписанному стриму сделок '
             'фьючерса (EWMA или Parkinson/Garman–Klass), IV — по своим ногам.')
    add_para(doc,
             'Ограничение: на коротких окнах реализованная волатильность шумная, '
             'поэтому использовать её следует как фильтр/понижающий коэффициент, а '
             'не как жёсткий переключатель режима. Нужны минимальный размер выборки, '
             'сглаживание и явная индикация «мало данных» в панели. Иначе сигнал '
             'будет чаще ошибаться именно в моменты, когда решение особенно важно.')

    add_para(doc, '6.16. Приоритет 4. Аварийный стоп серии и статистика '
                  'проскальзывания.', bold=True)
    add_para(doc,
             'Отрицательный стартовый Profit open — осознанная ставка на возврат '
             'diff, но без контроля кумулятивного результата серия может тянуть счёт '
             'вниз. Предлагается считать фактический P&L серии по исполненным парам '
             '(средневзвешенные цены из fill_info/trade_dict, комиссии и стоимость '
             'пункта), останавливать котирование при пороге убытка и уведомлять '
             'оператора. Важно определить границы серии: смена инструмента, смена '
             'режима, ручной сброс или заданный интервал — иначе стоп будет '
             'срабатывать на историческом убытке.')
    add_para(doc,
             'Одновременно стоит вести расхождение расчётного и фактического '
             'профита пары. Это метрика проскальзывания между compute_targets и '
             'вторым исполнением; она полезна для калибровки indent и для оценки '
             'качества sec.target. Считаю эту статистику обязательной до введения '
             'жёсткого стопа: без неё порог убытка будет выбран наугад.')

    add_para(doc, '6.17. Приоритет 5. Заморозка Diff.spread и следующий уровень '
                  'стакана.', bold=True)
    add_para(doc,
             'Пока своя заявка стоит на best ask/bid, середина спреда «заражена», и '
             'Diff.spread замораживается на последнем валидном значении. В '
             'быстром рынке решение о следующем режиме принимается по устаревшим '
             'данным. Альтернатива — считать середину по следующему уровню стакана '
             'за собственной заявкой (стакан Финама приходит целиком), чтобы сигнал '
             'продолжал жить во время торговли без самоиндукции.')
    add_para(doc,
             'Моё мнение: это полезный паллиатив, но не замена заморозке. В тонком '
             'стакане следующий уровень может быть далеко или выставлен '
             'маркет-мейкером «для вида», поэтому нужны проверки разумности: '
             'минимальный объём на уровне, ограничение ширины, сопоставление с '
             'Diff.theor и, при сомнении, возврат к последнему валидному значению. '
             'Полное решение — не одна эвристика, а комбинация «следующий уровень + '
             'валидация + заморозка как резерв».')

    add_para(doc, '6.18. Вторая очередь: роллирование, конец сессии, единый учёт '
                  'и документация конфигураций.', bold=True)
    add_bullet(doc, 'Роллирование пар за N дней до экспирации ближней ноги с '
                    'уведомлением оператора; отдельно контролировать pin risk и '
                    'скачки IV в последние дни.')
    add_bullet(doc, 'Запрет новых заявок в последние минуты торговой сессии: '
                    'спреды расширяются, sec.target может не существовать, а '
                    'исполнение — быть хуже расчётного.')
    add_bullet(doc, 'Единый журнал сделок Finam + QUIK (см. 6.14) и регламент '
                    'сверки позиций перед стартом и после серии.')
    add_bullet(doc, 'Документировать для оператора связку «конфигурация пары → '
                    'ожидаемый знак гаммы/веги» и чек-лист выбора ног под текущий '
                    'режим рынка (боковик, тренд, расширение IV).')

    add_para(doc, '6.19. Рекомендуемый порядок внедрения.', bold=True)
    add_para(doc, '1. Файл состояния pair_active с ожидаемым изменением дельты — '
                  'минимальная координация котировщика и Option-Lab.')
    add_para(doc, '2. Сверка/объединение журналов Finam и QUIK — корректная '
                  'позиция и дельта для обеих программ.')
    add_para(doc, '3. Греки на панели и прогноз дельты планируемой пары — '
                  'осознанный выбор конфигурации и контроль знака гаммы.')
    add_para(doc, '4. Фильтр IV против реализованной волатильности — повышение '
                  'качества входа в цикл.')
    add_para(doc, '5. Аварийный стоп серии и статистика проскальзывания — защита '
                  'от затяжного убытка и калибровка параметров.')
    add_para(doc, '6. Заморозка/следующий уровень, роллирование и запрет заявок в '
                  'конце сессии — вторая очередь, после стабилизации интеграции.')

    # ================= 7. ИЗМЕНЕНИЯ ВЕРСИИ =================
    add_heading(doc, '7. Изменения последней версии', level=1)
    add_bullet(doc, 'Добавлен лимит гарантийного обеспечения limit_gm (по умолчанию '
                    '50%) и спинбокс «GM,%:» в одной строке с числом циклов '
                    '(диапазон 1…100, шаг 1).')
    add_bullet(doc, 'Добавлены current_gm() (расчёт фактического GM из '
                    '_account_data) и gm_blocks_order() — запрет заявок, '
                    'увеличивающих абсолютную позицию по опциону при GM выше '
                    'лимита; уведомление в окно сообщений с антиспамом 5 с.')
    add_bullet(doc, 'Контроль GM встроен перед фактической постановкой заявок в '
                    '_requote (фаза 1) и run_balance (фаза 2).')
    add_bullet(doc, 'В сообщение о применении лимита добавлен фактический GM: '
                    '«Лимит GM: N% (факт X%)».')
    add_bullet(doc, 'Галки Th и Sp для обоих режимов (Open и Close) включены по '
                    'умолчанию при запуске программы.')
    add_bullet(doc, 'Ширина спинбокса числа циклов уменьшена до 4 знаков, чтобы '
                    'разместить GM в той же строке без переноса.')
    add_bullet(doc, 'Актуализировано настоящее описание: убраны устаревшие '
                    'упоминания дубликата toggle_flags, скорректированы этапы '
                    'запуска, загрузки инструментов и работы с CSV-кэшем.')
    add_bullet(doc, 'Раздел 6 дополнен стратегическим анализом «зигзага», '
                    'распределением ролей с Option-Lab Trade, интеграционными '
                    'механизмами (pair_active, сверка журналов, запас GM), '
                    'греками/прогнозом дельты, сигналом IV-vs-реализованная '
                    'волатильность, стопом серии и приоритетами внедрения.')

    # ================= ФУТЕР =================
    doc.add_paragraph()
    footer = doc.add_paragraph()
    footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = footer.add_run('— Конец документа —')
    r.font.name = 'Times New Roman'
    r.font.size = Pt(10)
    r.italic = True
    r.font.color.rgb = RGBColor(0x80, 0x80, 0x80)

    return doc


if __name__ == '__main__':
    document = build_document()
    out = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                       '09MyQuoter_Описание.docx')
    document.save(out)
    print(f'Готово: {out}')