"""SEAM 自動測試（Playwright + Chromium，以 file:// 開啟）。
用法：python -I tests/test_seam.py [SEAM_vX.Y.html]   （預設取 repo 裡版本號最大的主程式）
測試資料一律虛構。"""
import json, pathlib, re, sys, tempfile
sys.stdout.reconfigure(encoding="utf-8")  # Windows 主控台預設 cp950，印不出部分字元（python -I 不讀 PYTHONIOENCODING）
from playwright.sync_api import sync_playwright

ROOT = pathlib.Path(__file__).resolve().parent.parent
def newest():
    ver = lambda f: tuple(int(x) for x in re.findall(r'\d+', f.stem))
    return max(ROOT.glob('SEAM_v*.html'), key=ver)
HTML = pathlib.Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else newest()
URL = HTML.as_uri()

results = []
def ok(name, cond, detail=''):
    results.append((bool(cond), name, detail))

ADD_STUDENT = """(name) => { DATA.students.push({ id: uid('s'), name, class: '資一甲', seat: '1', studentId: 'T' + Math.random().toString().slice(2, 8),
    status: '在學', category: '學習障礙' }); migrateData(); scheduleSave(); renderCurrentTab(); }"""

with sync_playwright() as p:
    b = p.chromium.launch()
    ctx = b.new_context(accept_downloads=True)
    external = []
    ctx.route(re.compile(r'^https?://'), lambda r: (external.append(r.request.url), r.abort()))
    pg = ctx.new_page(); errs = []
    pg.on('pageerror', lambda e: errs.append(str(e)))
    msgs = []
    def dlg(d):
        msgs.append((d.type, d.message)); d.accept()
    pg.on('dialog', dlg)
    pg.goto(URL); pg.wait_for_load_state('load')
    toast = lambda: pg.inner_text('#toast').strip()

    ver = pg.evaluate('APP_VERSION')
    ok('版本號與檔名一致', ver in HTML.name.replace('_', ''), ver)
    html = HTML.read_text(encoding='utf-8')
    ok('沒有 Google 字型', 'googleapis' not in html and 'gstatic' not in html)
    ok('分頁名稱「特教行政管理系統 SEAM」', pg.title() == '特教行政管理系統 SEAM', pg.title())
    nav = pg.locator('.nav-item').all_inner_texts()
    ok('側欄：總覽…系統設定', [t.splitlines()[-1].strip() for t in nav] == ['總覽', '學生資料', '分組課表', '成績管理', '經費管理', '系統設定'], nav)

    # 各頁沒有英文小標、沒有 JS 錯誤
    eng = []
    for t in ['dashboard', 'students', 'schedule', 'grades', 'budget', 'settings']:
        pg.evaluate(f"setTab('{t}')")
        eng += [x for x in pg.locator('.eyebrow').all_inner_texts() if re.fullmatch(r'[A-Za-z ]+', x.strip())]
    ok('沒有英文小標', not eng, eng)

    # 設定頁用詞與按鈕
    pg.evaluate("setTab('settings')")
    heads = [h.strip() for h in pg.locator('#content .panel-head h3').all_inner_texts()]
    ok('區塊「學校資訊」「備份與還原」', '學校資訊' in heads and '備份與還原' in heads, heads)
    ok('按鈕「儲存設定」', pg.locator('#content button:text-is("儲存設定")').count() == 1)
    row = pg.locator('#content .panel:has(h3:text-is("備份與還原")) button')
    labels = [x.strip() for x in row.all_inner_texts()]
    ok('備份區按鈕順序', labels == ['下載備份', '還原備份', '清除資料'], labels)
    cls = row.evaluate_all('bs => bs.map(b => b.className)')
    ok('按鈕樣式：主要、一般、危險', cls == ['btn btn-primary', 'btn', 'btn btn-danger'], cls)
    pg.click('#content button:text-is("儲存設定")')
    ok('儲存設定提示', toast() == '已儲存設定', toast())

    # 新增測試學生
    pg.evaluate(ADD_STUDENT, '測試甲'); pg.evaluate(ADD_STUDENT, '測試乙')
    pg.wait_for_timeout(500)
    ok('兩位測試學生', pg.evaluate('DATA.students.length') >= 2)

    # 關閉頁面不跳出提醒，且延遲寫入的修改不遺失
    n_before = len(msgs)
    pg.evaluate(ADD_STUDENT, '測試丙')        # 0.35 秒後才寫入；立刻重新載入
    pg.reload(); pg.wait_for_load_state('load')
    ok('重新載入時沒有「要離開網站嗎？」', not any(t == 'beforeunload' for t, _ in msgs[n_before:]), msgs[n_before:])
    ok('最後一筆修改沒有遺失', '測試丙' in pg.evaluate('DATA.students.map(s => s.name)'))
    count = pg.evaluate('DATA.students.length')

    # 下載備份
    pg.evaluate("setTab('settings')")
    with pg.expect_download() as dl:
        pg.click('#content button:text-is("下載備份")')
    path = dl.value.path(); data = json.loads(pathlib.Path(path).read_text(encoding='utf-8'))
    ok('備份檔名', re.fullmatch(r'SEAM_\d{10}\.json', dl.value.suggested_filename), dl.value.suggested_filename)
    ok('備份最外層 app/version/exportedAt', data.get('app') == 'SEAM' and data.get('version') == ver and 'exportedAt' in data)
    ok('下載後提示「已下載備份檔」', toast() == '已下載備份檔', toast())

    # 清除資料：問兩次
    n_before = len(msgs)
    pg.click('#content button:text-is("清除資料")')
    got = [m for _, m in msgs[n_before:]]
    ok('清除資料問兩次', got == ['確定要清除資料嗎？此動作無法復原，請先下載備份。', '再確認一次：真的要清除所有資料嗎？'], got)
    ok('清除後提示', toast() == '已清除資料', toast())

    # 還原備份
    n_before = len(msgs)
    pg.set_input_files('#import-file', path)
    pg.wait_for_function(f'DATA.students.length === {count}')
    got = [m for _, m in msgs[n_before:]]
    ok('還原確認文字', any(re.match(r'目前 \d+ 位學生，備份檔 \d+ 位學生。還原會取代目前所有資料，確定要還原嗎？', m) for m in got), got)
    pg.wait_for_timeout(200)
    ok('還原後提示「已還原備份」', toast() == '已還原備份', toast())

    # 擋下其他系統的備份
    tmp = pathlib.Path(tempfile.mkdtemp())
    for app, body in [('IST', {'app': 'IST', 'version': 'v1.7', 'records': [], 'settings': {}}),
                      ('SEIA', {'app': 'SEIA', 'version': 'beta', 'v': 1, 'cases': []})]:
        f = tmp / f'{app}.json'; f.write_text(json.dumps(body), encoding='utf-8')
        pg.set_input_files('#import-file', str(f)); pg.wait_for_timeout(300)
        ok(f'擋下 {app} 備份', toast() == f'這是 {app} 的備份檔，請在 {app} 還原，目前資料未變動'
           and pg.evaluate('DATA.students.length') == count, toast())

    # 提示訊息不加 ✓、確認視窗用字
    ok('程式中的提示訊息沒有 ✓ 開頭', not re.search(r"showToast\(['`]✓", html))
    ok('沒有「記錄」名詞誤用（成績記錄、尚無記錄）', '成績記錄' not in html and '尚無記錄' not in html)

    # 狀態列與 7 天備份提醒（規範 11.1、13.3）
    pill = lambda: pg.inner_text('#savepill')
    banner = lambda: pg.locator('#backup-banner').is_visible()
    ok('側欄不再顯示上次備份', pg.locator('#backup-status').count() == 0)
    ok('狀態列不加 role=status', pg.get_attribute('#savepill', 'role') is None)
    box = pg.locator('#savepill').bounding_box(); vp = pg.viewport_size
    ok('狀態列固定在畫面右下角', pg.evaluate("getComputedStyle(document.getElementById('savepill')).position") == 'fixed'
       and box and vp['width'] - (box['x'] + box['width']) < 40 and vp['height'] - (box['y'] + box['height']) < 40, box)
    ok('狀態列有「儲存」「備份」按鈕', pg.locator('#savepill button').all_inner_texts() == ['儲存', '備份'])
    def set_backup(days_ago):
        pg.evaluate(f"DATA.meta.lastBackupAt = new Date(Date.now() - {days_ago} * 86400000).toISOString(); updateBackupStatus()")
    set_backup(6)
    ok('6 天：不逾期、不顯示提醒', '已逾' not in pill() and not banner(), pill())
    roc = pg.evaluate("fmtDateTime(DATA.meta.lastBackupAt).split(' ')[0]")
    ok('上次備份以民國年顯示', re.fullmatch(r'1\d\d/\d\d/\d\d', roc) and f'上次備份 {roc}' in pill(), pill())
    set_backup(8)
    ok('8 天：狀態列標示「已逾 7 天」', '（已逾 7 天）' in pill(), pill())
    ok('8 天：頁面上方提醒', banner() and '已 8 天未備份' in pg.inner_text('#backup-banner-text'), pg.inner_text('#backup-banner-text'))
    pg.evaluate("delete DATA.meta.lastBackupAt; updateBackupStatus()")
    ok('從未備份：「尚未備份」與頁面上方提醒', '｜尚未備份' in pill() and banner(), pill())
    with pg.expect_download():
        pg.click('#backup-banner button:text-is("立即備份")')
    ok('按「立即備份」後提醒消失', not banner() and '已逾' not in pill(), pill())
    pg.click('#savepill button:text-is("儲存")')
    ok('按「儲存」的提示', toast() == '已儲存到這台電腦的瀏覽器', toast())
    ok('儲存後顯示時間', re.search(r'✓ 已自動儲存 \d\d:\d\d:\d\d', pill()), pill())
    hh = pg.evaluate("(() => { LAST_SAVED = new Date(2026, 10, 4, 0, 5, 9); updateBackupStatus(); return document.getElementById('savepill').textContent; })()")
    ok('午夜顯示 00:05:09', '已自動儲存 00:05:09' in hh, hh)
    bad = pg.evaluate("""(async () => { const o = Storage.prototype.setItem; Storage.prototype.setItem = () => { throw new Error('quota'); };
        await saveData(); Storage.prototype.setItem = o; const p = document.getElementById('savepill'); return [p.className, p.textContent]; })()""")
    ok('無法儲存時狀態列為紅色並提示', bad[0] == 'bad' and '儲存失敗：請勿關閉頁面，並盡快下載備份' in bad[1], bad)
    pg.evaluate('saveData()')
    ok('恢復後狀態列回到正常', pg.get_attribute('#savepill', 'class') == '')
    pg.emulate_media(media='print')
    ok('列印時隱藏狀態列與提醒', not pg.locator('#savepill').is_visible() and not banner())
    pg.emulate_media(media='screen')

    # 列印標題下方的學年度學期（規範第 14 節）
    term_at = """(iso) => { const R = Date, f = new R(iso + 'T10:00:00');
        window.Date = class extends R { constructor(...a) { if (a.length) super(...a); else super(f.getTime()); } static now() { return f.getTime(); } };
        try { return printTermLabel(); } finally { window.Date = R; } }"""
    pg.evaluate("DATA.settings.currentYear = ''; DATA.settings.currentSemester = ''")
    cases = {'2026-07-31': '114 學年度第 2 學期', '2026-08-01': '115 學年度第 1 學期',
             '2027-01-31': '115 學年度第 1 學期', '2027-02-01': '115 學年度第 2 學期'}
    got = {d: pg.evaluate(term_at, d) for d in cases}
    ok('未設定時依日期推算學年度學期（8/1、2/1 分界）', got == cases, got)
    pg.evaluate("DATA.settings.currentYear = '116'; DATA.settings.currentSemester = '2'")
    ok('有設定時用系統設定的學年度學期', pg.evaluate('printTermLabel()') == '116 學年度第 2 學期')
    with pg.expect_popup() as pop:
        pg.evaluate("_doDeidentExport('all')")
    w = pop.value; w.wait_for_load_state('load')
    ok('名冊列印有學年度學期', '116 學年度第 2 學期' in w.inner_text('.meta'), w.inner_text('.meta'))
    w.close()
    pg.evaluate("""DATA.schedules.push({ id: 'sch_t', title: '測試教師課表', periods: [{ period: '1', days: DAY_NAMES.map(() => '') }] }); scheduleSave()""")
    with pg.expect_popup() as pop:
        pg.evaluate("exportSchedulePDF('sch_t')")
    w = pop.value; w.wait_for_load_state('load')
    ok('課表列印有學年度學期', '116 學年度第 2 學期' in w.inner_text('body'))
    w.close()

    # 目前學期依日期自動、IEP 預設下一個要寫的學期（2026-11-04）
    at = lambda fn, iso: pg.evaluate("""([fn, iso]) => { const R = Date, f = new R(iso + 'T10:00:00');
        window.Date = class extends R { constructor(...a) { if (a.length) super(...a); else super(f.getTime()); } static now() { return f.getTime(); } };
        try { const t = window[fn](new Date()); return t.year + '/' + t.sem; } finally { window.Date = R; } }""", [fn, iso])
    iep = {'2026-09-01': '115/1', '2026-12-15': '115/2', '2027-01-20': '115/2', '2027-03-01': '115/2',
           '2027-05-10': '116/1', '2027-07-31': '116/1', '2027-08-01': '116/1'}
    got = {d: at('iepDefaultTerm', d) for d in iep}
    ok('IEP 預設學期（12～1 月→第二學期、5～7 月→下一學年度第一學期）', got == iep, got)
    pg.evaluate("DATA.settings.currentYear = ''; DATA.settings.currentSemester = ''; renderShell(); renderCurrentTab();")
    auto = pg.evaluate("(() => { const t = termByDate(new Date()); return t.year + '學年度第' + t.sem + '學期'; })()")
    ok('設定留白時副標依日期顯示學年度學期', pg.inner_text('.brand-school').endswith(auto), pg.inner_text('.brand-school'))
    pg.evaluate("setTab('settings')")
    pg.click('#content button:text-is("儲存設定")')
    ok('儲存設定後副標格式不變', pg.inner_text('.brand-school').endswith(auto), pg.inner_text('.brand-school'))
    mig = pg.evaluate("""(() => { const a = termByDate(new Date()); const keep = [DATA.settings.currentYear, DATA.settings.currentSemester];
        DATA.settings.currentYear = a.year; DATA.settings.currentSemester = a.sem; delete DATA.meta.termAuto; migrateData(); const r1 = [DATA.settings.currentYear, DATA.settings.currentSemester];
        DATA.settings.currentYear = '110'; DATA.settings.currentSemester = '2'; delete DATA.meta.termAuto; migrateData(); const r2 = [DATA.settings.currentYear, DATA.settings.currentSemester];
        DATA.settings.currentYear = keep[0]; DATA.settings.currentSemester = keep[1]; return [r1, r2]; })()""")
    ok('舊設定等於今天的學期→改為自動；不同→保留手動', mig == [['', ''], ['110', '2']], mig)
    pg.evaluate("DATA.settings.iepTemplate = 'data:x;base64,AA=='; setTab('students')")
    sid = pg.evaluate("DATA.students[0].id")
    pg.evaluate(f"openIEPExportModal('{sid}')")
    d = pg.evaluate("iepDefaultTerm()")
    ok('匯出 IEP 先選學年度學期，預設下一個要寫的學期', pg.input_value('#iep-year') == d['year'] and pg.input_value('#iep-sem') == d['sem'], (pg.input_value('#iep-year'), d))
    ph = pg.evaluate("(() => { const p = iepPlaceholders(DATA.students[0], {year: '116', sem: '2'}); return [p['{{學年度}}'], p['{{學期}}']]; })()")
    ok('IEP 佔位符用所選的學期', ph == ['116', '二'], ph)
    pg.evaluate("closeModal(); delete DATA.settings.iepTemplate")

    # 學生資料頁按鈕、課表節次名稱（2026-11-04）
    pg.evaluate("setTab('students')")
    btns = [x.strip() for x in pg.locator('#content .topbar-actions button').all_inner_texts()]
    ok('學生資料頁沒有「批次匯出 IEP」', '批次匯出 IEP' not in btns, btns)
    ok('按鈕「匯出學生名單」「去識別化列印」', '匯出學生名單' in btns and '去識別化列印' in btns and not any('SEIA' in b or 'PDF' in b for b in btns), btns)
    pg.evaluate("DATA.students.push({id: uid('s'), name: '測試二年級', class: '資二甲', seat: '2', studentId: 'T9', status: '在學', category: '學習障礙'}); migrateData();")
    pg.evaluate('openSeiaExport()')
    first = pg.locator('#modal-root .modal-foot button').first
    n1 = pg.evaluate("DATA.students.filter(s => !isArchived(s) && seiaStudent(s).grade === '一').length")
    ok('匯出名單預設（主要按鈕）為一年級在學學生', first.inner_text().startswith('一年級在學學生') and 'btn-primary' in first.get_attribute('class') and f'（{n1} 人）' in first.inner_text(), first.inner_text())
    with pg.expect_download() as dl3:
        first.click()
    names = [x['name'] for x in json.loads(pathlib.Path(dl3.value.path()).read_text(encoding='utf-8'))['students']]
    ok('一年級名單不含二年級學生', '測試二年級' not in names and len(names) == n1, names)
    labels = pg.evaluate("['1','2','10','11','一','第三節','早自習'].map(periodLabel)")
    ok('節次以國字顯示', labels == ['一', '二', '十', '十一', '一', '第三節', '早自習'], labels)
    pg.evaluate("setTab('schedule')")
    cells = pg.locator('#content .sched-period').all_inner_texts()
    ok('課表節次欄', cells[:2] == ['一', '二'], cells[:3])
    heads7 = pg.locator('#content .sched-card').first.locator('.sched-head').all_inner_texts()
    ok('課表表頭為星期一～星期五', heads7 == ['節次', '星期一', '星期二', '星期三', '星期四', '星期五'], heads7)
    ok('「列印課程分組」按鈕', pg.locator('#content button:text-is("列印課程分組")').count() >= 1 and pg.locator('#content button:has-text("匯出 PDF")').count() == 0)

    # 列印視窗：不連網、會出現
    with pg.expect_popup() as pop:
        pg.evaluate("openPrintWindow('測試列印','<p>測試</p>')")
    w = pop.value; w.wait_for_load_state('load')
    ok('列印視窗有內容', '測試' in w.inner_text('body'))
    ok('列印視窗不載入外部樣式表', w.evaluate("document.querySelectorAll('link[rel=stylesheet]').length") == 0)
    w.close()

    # v1.8：成績管理預設本學期（2026-11-29）
    pg.evaluate("DATA.settings.currentYear = ''; DATA.settings.currentSemester = ''; UI.gradeYear = null")
    key = pg.evaluate("currentGradeKey()")
    pg.evaluate("""DATA.gradeRecords.push({id: 'g_old', year: '100', semester: '上學期', subject: '舊科目', entries: []}); setTab('grades')""")
    active = pg.locator('#content .year-chip.active').inner_text().strip()
    ok('成績管理預設本學期', active == pg.evaluate(f"_pl('{key}')"), active)
    ok('本學期沒有成績表時，仍列出本學期按鈕', pg.locator('#content .year-chip').count() >= 3)
    pg.evaluate("openGradePrintModal()")
    ok('列印成績冊預設本學期（有資料時）或全部', pg.input_value('#gp-year') in (key, 'all'), pg.input_value('#gp-year'))
    pg.evaluate("closeModal(); DATA.gradeRecords = DATA.gradeRecords.filter(r => r.id !== 'g_old')")

    # v1.8：學生列表姓名下方不顯示性別
    pg.evaluate("DATA.students[0].gender = '男'; setTab('students')")
    cell = pg.locator('#content tbody tr').first.locator('td').nth(2).inner_text()
    ok('姓名下方不顯示性別', '男' not in cell, cell)

    # v1.8：機關代碼、請購系統連結
    pg.evaluate("setTab('settings')")
    pg.fill('input[name=agencyCode]', '0099999')
    pg.click('#content button:text-is("儲存設定")')
    ok('機關代碼存入設定', pg.evaluate('DATA.settings.agencyCode') == '0099999')
    pg.evaluate("setTab('budget')")
    link = pg.locator('#content .topbar-actions a:has-text("開啟請購系統")')
    ok('經費頁有請購系統連結（另開分頁）', link.get_attribute('href') == 'https://eipnsh.k12ea.gov.tw/'
       and link.get_attribute('target') == '_blank' and 'noopener' in (link.get_attribute('rel') or ''))
    ok('經費頁顯示機關代碼', '機關代碼 0099999' in pg.inner_text('#content .topbar-actions'))
    ok('經費頁沒有複製按鈕', pg.locator('#content .topbar-actions button:has-text("複製")').count() == 0)

    # v1.8：計畫代碼、執行％／動支％、請購明細（數字取自學校報表範例：核定 23,000、實支 20,000、請購 2,483）
    pg.evaluate("""DATA.budgetTables.push({id: 'tbl_t', year: '115', title: '測試經費', planLabel: '特教資源經費', planCode: '115T0703', rows: []});
        UI.budgetYear = '115'; renderBudget(); openRowModal('tbl_t')""")
    pg.fill('#row-form input[name=name]', '業務費'); pg.fill('#f-budget', '23000')
    rows = [('115-05-21', 'T11507000009-1', '1500', 'spent'), ('115-11-26', 'T11507000037-1', '18500', 'spent'), ('', 'T11507000044', '2483', 'pending')]
    for _, no, amt, st in rows:
        pg.click('#modal-root button:text-is("＋ 新增請購")')
        last = pg.locator('#purchase-list tbody tr').last
        last.locator('input[aria-label=請購單編號]').fill(no)
        last.locator('input[aria-label=金額]').fill(amt)
        last.locator('select').select_option(st)
    ok('有明細時實支、請購未銷自動加總且鎖住', pg.input_value('#f-spent') == '20000' and pg.input_value('#f-pending') == '2483'
       and pg.evaluate("document.getElementById('f-spent').readOnly"), (pg.input_value('#f-spent'), pg.input_value('#f-pending')))
    pg.click('#modal-root button:text-is("儲存")')
    tot = pg.evaluate("DATA.budgetTables.find(t => t.id === 'tbl_t').rows.find(r => r.isTotal)")
    ok('合計：實支 20000、請購 2483、餘額 517', (tot['spent'], tot['pending'], tot['balance']) == (20000, 2483, 517), tot)
    card = pg.inner_text('#content .budget-table-card')
    ok('卡片顯示計畫代碼', '計畫代碼 115T0703' in card)
    ok('卡片顯示執行 87.0%・動支 97.8%（與報表 86.96、97.75 一致）', '執行 87.0%・動支 97.8%' in card, card[:200])
    ok('經費表格沒有「運用情形」欄', '運用情形' not in pg.locator('#content .budget-table-card thead').first.inner_text())
    pg.click('#content .budget-table-card button[aria-label=查看明細]')
    ok('展開可看到請購明細', 'T11507000044' in pg.inner_text('#modal-root') and '請購中' in pg.inner_text('#modal-root'))
    pg.evaluate("closeModal()")
    rid = pg.evaluate("DATA.budgetTables.find(t => t.id === 'tbl_t').rows[0].id")
    pg.evaluate(f"openRowModal('tbl_t', '{rid}')")
    pg.locator('#purchase-list tbody tr').last.locator('select').select_option('spent')
    pg.click('#modal-root button:text-is("儲存")')
    tot = pg.evaluate("DATA.budgetTables.find(t => t.id === 'tbl_t').rows.find(r => r.isTotal)")
    ok('請購改為已核銷 → 計入實支', (tot['spent'], tot['pending']) == (22483, 0), tot)
    # 舊資料（沒有明細）維持手填
    pg.evaluate("""DATA.budgetTables.find(t => t.id === 'tbl_t').rows.unshift({id: 'row_old', item: '差旅費', name: '舊項目', budget: 1000, spent: 300, certified: 0, pending: 100, balance: 600, notes: '舊說明'});
        recalcTableTotal(DATA.budgetTables.find(t => t.id === 'tbl_t')); openRowModal('tbl_t', 'row_old')""")
    ok('沒有明細的舊項目可手填', not pg.evaluate("document.getElementById('f-spent').readOnly") and pg.input_value('#f-spent') == '300')
    pg.click('#modal-root button:text-is("儲存")')
    old = pg.evaluate("DATA.budgetTables.find(t => t.id === 'tbl_t').rows.find(r => r.id === 'row_old')")
    ok('舊項目儲存後數字與說明不變', (old['spent'], old['pending'], old['notes'], old['purchases']) == (300, 100, '舊說明', []), old)
    pg.evaluate("setTab('dashboard')")
    ok('總覽有年度動支率與執行率', '年度動支率' in pg.inner_text('#content') and '執行率（只算實支）' in pg.inner_text('#content'))
    ok('總覽卡片沒有重複的小字', not re.search(r'涵蓋 \d+ 種|項經費計畫|結報日期', pg.inner_text('#content .cards')), pg.inner_text('#content .cards'))

    # v1.8：卡片放「新增請購」，「新增項目」移到「編輯計畫」；側欄經費圖示用 $
    ok('側欄經費管理圖示為 $（不是 ¥）', '¥' not in pg.inner_text('.sidebar') and pg.evaluate("TABS.find(x => x.id === 'budget').icon") == '$')
    pg.evaluate("UI.budgetYear = '115'; setTab('budget')")
    card = pg.locator('#content .budget-table-card:has-text("測試經費")')
    ok('卡片有「新增請購」、沒有「新增項目」', card.locator('button:text-is("＋ 新增請購")').count() == 1 and card.locator('button:has-text("新增項目")').count() == 0)
    btns = [x.strip() for x in card.locator('.panel-head button').all_inner_texts()]
    ok('卡片上方只有「編輯計畫」「新增請購」', btns == ['編輯計畫', '＋ 新增請購'], btns)
    ok('每列只有 👁 與 ✎（刪除移到項目視窗）', card.locator('tbody button[aria-label=刪除]').count() == 0)
    ra = card.locator('tbody tr').first.locator('.cell-actions button').evaluate_all('bs => bs.map(b => b.getAttribute("aria-label"))')
    ok('經費每列操作為「查看明細」「編輯項目」', ra == ['查看明細', '編輯項目'], ra)
    card.locator('button:text-is("編輯計畫")').click()
    ok('編輯計畫裡有「已完成結報」與「刪除整份」', pg.locator('#modal-root input[name=completed]').count() == 1 and pg.locator('#modal-root button:text-is("刪除整份經費計畫")').count() == 1)
    ok('「編輯計畫」裡有「新增項目」', pg.locator('#modal-root button:text-is("＋ 新增項目")').count() == 1)
    pg.click('#modal-root button:text-is("＋ 新增項目")')
    ok('按「新增項目」開啟新增經費項目', '新增經費項目' in pg.inner_text('#modal-root h3'))
    pg.evaluate("closeModal()")
    pg.locator('#content .budget-table-card:has-text("測試經費") button:text-is("＋ 新增請購")').click()
    pg.select_option('#purchase-form select[name=rowId]', 'row_old')
    pg.fill('#purchase-form input[name=no]', 'T999'); pg.fill('#purchase-form input[name=amount]', '200')
    n_before = len(msgs)
    pg.click('#modal-root button:text-is("儲存")')
    ok('舊項目第一次加請購會先確認', any('改由明細加總' in m for _, m in msgs[n_before:]))
    old = pg.evaluate("DATA.budgetTables.find(t => t.id === 'tbl_t').rows.find(r => r.id === 'row_old')")
    ok('新增請購存入該項目並重新加總', len(old['purchases']) == 1 and (old['spent'], old['pending'], old['balance']) == (0, 200, 800), old)
    ok('新增請購提示', toast() == '已新增請購', toast())
    pg.evaluate("""DATA.budgetTables.push({id: 'tbl_empty', year: '115', title: '空計畫', planLabel: '其他經費', rows: []}); renderBudget()""")
    pg.locator('#content .budget-table-card:has-text("空計畫") button:text-is("＋ 新增請購")').click()
    ok('沒有項目時提示先到編輯計畫新增', toast() == '請先在「編輯計畫」新增經費項目' and not pg.inner_text('#modal-root').strip(), toast())
    pg.evaluate("DATA.budgetTables = DATA.budgetTables.filter(t => t.id !== 'tbl_empty')")

    # v1.8：已完成結報、刪除整份、刪除項目都在視窗裡
    pg.evaluate("""DATA.budgetTables.push({id: 'tbl_d', year: '115', title: '刪除測試', planLabel: '其他經費', rows: [{id: 'rd', item: '雜支', name: '甲', budget: 10}]});
        recalcTableTotal(DATA.budgetTables.find(t => t.id === 'tbl_d')); UI.budgetShowCompleted = false; renderBudget(); openTableModal('tbl_d')""")
    pg.check('#modal-root input[name=completed]'); pg.click('#modal-root button:text-is("儲存")')
    ok('勾選已完成結報後卡片隱藏', pg.evaluate("DATA.budgetTables.find(t => t.id === 'tbl_d').completed") is True
       and pg.locator('#content .budget-table-card:has-text("刪除測試")').count() == 0)
    pg.evaluate("UI.budgetShowCompleted = true; renderBudget()")
    ok('已完成結報顯示為標籤', pg.locator('#content .budget-table-card:has-text("刪除測試") .due-badge:text-is("已完成結報")').count() == 1)
    pg.evaluate("openRowModal('tbl_d', 'rd')"); pg.click('#modal-root button:text-is("刪除項目")')
    ok('項目視窗可刪除項目', not any(r['id'] == 'rd' for r in pg.evaluate("DATA.budgetTables.find(t => t.id === 'tbl_d').rows")) and not pg.inner_text('#modal-root').strip())
    pg.evaluate("openTableModal('tbl_d')"); pg.click('#modal-root button:text-is("刪除整份經費計畫")')
    ok('編輯計畫視窗可刪除整份', pg.evaluate("DATA.budgetTables.some(t => t.id === 'tbl_d')") is False and not pg.inner_text('#modal-root').strip())
    pg.evaluate("UI.budgetShowCompleted = false")

    # v1.8：總覽不再有重複側欄的「前往…」按鈕
    pg.evaluate("setTab('dashboard')")
    ok('總覽沒有「前往學生資料」「前往經費管理」', pg.locator('#content button:has-text("前往")').count() == 0)

    # v1.8：置中、動支用詞、操作按鈕、快速檢視、去識別化列印（2026-11-30 第二批）
    pg.evaluate("setTab('dashboard')")
    ok('總覽學生名單置中', pg.evaluate("getComputedStyle(document.querySelector('.dash-roster td')).textAlign") == 'center')
    ok('總覽用「動支」不用「已用」', '已用' not in pg.inner_text('#content') and '動支（含核銷／請購）' in pg.inner_text('#content'))
    pg.evaluate("setTab('budget')")
    ok('趨勢圖圖例「動支」', '已運用' not in pg.inner_text('#content'))
    pg.evaluate("setTab('schedule')")
    st = pg.evaluate("(() => { const c = getComputedStyle(document.querySelector('.sched-cell.editable')); return [c.alignItems, c.justifyContent, c.textAlign]; })()")
    ok('課表格子水平、垂直置中', st == ['center', 'center', 'center'], st)
    pg.evaluate("""DATA.gradeRecords.push({id: 'g_c', year: currentTerm().year, semester: currentTerm().sem === '2' ? '下學期' : '上學期', subject: '置中測試', teacher: '甲', examCount: 3,
        entries: [{id: 'e1', class: '資一甲', seat: '1', studentId: 'T1', name: '測試', daily: 80}]}); UI.gradeYear = null; setTab('grades')""")
    ok('成績表數字置中', pg.evaluate("getComputedStyle(document.querySelector('.grade-table td.num')).textAlign") == 'center')
    pg.evaluate("DATA.gradeRecords = DATA.gradeRecords.filter(r => r.id !== 'g_c'); setTab('students')")
    acts = pg.locator('#content table.student-roster tbody tr').first.locator('.cell-actions button').evaluate_all('bs => bs.map(b => b.getAttribute("aria-label"))')
    ok('學生列只留檢視、編輯、IEP', acts == ['快速檢視', '編輯學生資料', '匯出 IEP'], acts)
    sid0 = pg.evaluate('DATA.students[0].id')
    pg.evaluate(f"openStudentModal('{sid0}')")
    ok('編輯視窗有「刪除學生」「學籍異動」', pg.locator('#modal-root button:text-is("刪除學生")').count() == 1 and pg.locator('#modal-root button:text-is("學籍異動")').count() == 1)
    pg.click('#modal-root button:text-is("學籍異動")')
    ok('從編輯視窗開學籍異動', '學籍異動' in pg.inner_text('#modal-root .modal-head'), pg.inner_text('#modal-root .modal-head'))
    pg.evaluate("closeModal(); DATA.students.push({id: 's_del', name: '刪除測試', class: '資三乙', seat: '9', studentId: 'TD', status: '在學', category: '自閉症'}); migrateData(); openStudentModal('s_del')")
    pg.click('#modal-root button:text-is("刪除學生")')
    ok('從編輯視窗刪除學生', not pg.evaluate("DATA.students.some(s => s.id === 's_del')") and not pg.inner_text('#modal-root').strip())
    pg.evaluate(f"DATA.students[0].gender = '女'; openQuickView('{sid0}')")
    ok('快速檢視不顯示性別', '女' not in pg.inner_text('#modal-root .modal-head'), pg.inner_text('#modal-root .modal-head'))
    pg.evaluate("closeModal(); DATA.students[0].condition = '學業性'; DATA.students[0].admission = '免試入學'")
    with pg.expect_popup() as pop:
        pg.evaluate("_doDeidentExport('all')")
    w = pop.value; w.wait_for_load_state('load')
    ph = [x.strip() for x in w.locator('thead th').all_inner_texts()]
    ok('去識別化列印 6 欄', ph == ['編號', '班級／學號', '姓名', '特教類別／障礙程度', '畢業國中／入學管道', '導師'], ph)
    body = w.inner_text('tbody')
    ok('列印不含座號、性別，第二行有學號與程度', '學業性' in body and '免試入學' in body and pg.evaluate('DATA.students[0].studentId') in body and '女' not in body)
    w.close()

    # v1.8：成績表卡片按鈕整併、經費表格對齊（2026-11-30 第三批）
    pg.evaluate("""DATA.gradeRecords.push({id: 'g_b', year: currentTerm().year, semester: currentTerm().sem === '2' ? '下學期' : '上學期', subject: '按鈕測試', teacher: '甲', examCount: 3,
        entries: [{id: 'eb', class: '資一甲', seat: '1', studentId: 'TB', name: '測試', daily: 80}]}); UI.gradeYear = null; setTab('grades')""")
    gc = pg.locator('#content .grade-card:has-text("按鈕測試")')
    gb = [x.strip() for x in gc.locator('.panel-head button').all_inner_texts()]
    ok('成績卡片只有「編輯成績表」', gb == ['編輯成績表'], gb)
    ok('成績每列只有 ✎', gc.locator('tbody button').count() == 1)
    gc.locator('button:text-is("編輯成績表")').click()
    ok('編輯成績表視窗有學生人數與「新增學生」', '共 1 人' in pg.inner_text('#modal-root') and pg.locator('#modal-root button:text-is("＋ 新增學生")').count() == 1)
    pg.click('#modal-root button:text-is("＋ 新增學生")')
    ok('新增學生視窗有「從名冊匯入學生」', pg.locator('#modal-root button:text-is("從名冊匯入學生")').count() == 1)
    pg.click('#modal-root button:text-is("從名冊匯入學生")')
    ok('按下後開啟名冊勾選', '從名冊匯入學生' in pg.inner_text('#modal-root h3'), pg.inner_text('#modal-root'))
    pg.evaluate("closeModal(); openEntryModal('g_b', 'eb')")
    ok('編輯成績視窗沒有匯入、有刪除', pg.locator('#modal-root button:text-is("從名冊匯入學生")').count() == 0 and pg.locator('#modal-root button:text-is("刪除此筆成績")').count() == 1)
    pg.click('#modal-root button:text-is("刪除此筆成績")')
    ok('從成績視窗刪除學生', pg.evaluate("DATA.gradeRecords.find(r => r.id === 'g_b').entries.length") == 0 and not pg.inner_text('#modal-root').strip())
    gc.locator('button:text-is("編輯成績表")').click()
    ok('視窗標題「編輯成績表」', pg.inner_text('#modal-root h3').strip() == '編輯成績表')
    pg.click('#modal-root button:text-is("刪除整份成績表")')
    ok('從編輯成績表刪除整份', not pg.evaluate("DATA.gradeRecords.some(r => r.id === 'g_b')") and not pg.inner_text('#modal-root').strip())
    pg.evaluate("UI.budgetYear = '115'; setTab('budget')")
    al = pg.evaluate("""(() => { const c = document.querySelector('.budget-table-card'); const td = c.querySelectorAll('tbody tr:first-child td'), th = c.querySelectorAll('thead th');
        const a = el => getComputedStyle(el).textAlign; return [a(th[0]), a(th[1]), a(th[2]), a(td[0]), a(td[1]), a(td[2]), a(td[6]), a(c.querySelector('.total-row td.num'))]; })()""")
    ok('經費：項目、名稱置中，金額靠右', al == ['center', 'center', 'right', 'center', 'center', 'right', 'right', 'right'], al)

    # v1.8：總覽學生名單、快速檢視精簡
    pg.evaluate("for (let i = 0; i < 20; i++) DATA.students.push({id: 'sx' + i, name: '多' + i, class: '資二甲', seat: String(i), studentId: 'TX' + i, status: '在學', category: '學習障礙'}); migrateData(); setTab('dashboard')")
    dh = [x.strip() for x in pg.locator('.dash-roster thead th').all_inner_texts()]
    ok('總覽名單欄位（不列特教類別）', dh == ['編號', '班級', '座號', '姓名', '導師', '輔導教師', '檢視'], dh)
    box = pg.locator('.dash-roster-wrap').bounding_box()
    ok('總覽名單固定高度、區塊內捲動', box['height'] <= 381 and pg.evaluate("(() => { const w = document.querySelector('.dash-roster-wrap'); return w.scrollHeight > w.clientHeight; })()"), box)
    pg.evaluate("DATA.students = DATA.students.filter(s => !s.id.startsWith('sx')); DATA.students[0].studentPhone = ''; DATA.students[0].parentName = '王大明'; openQuickView(DATA.students[0].id)")
    ok('快速檢視兩欄並排', pg.evaluate("getComputedStyle(document.querySelector('.qv-grid')).gridTemplateColumns.split(' ').length") == 2)
    labels = pg.locator('#modal-root .qv-label').all_inner_texts()
    pg.evaluate("closeModal(); DATA.students[0].condition = '學業性'; openQuickView(DATA.students[0].id)")
    ok('快速檢視有障礙程度', '障礙程度' in pg.locator('#modal-root .qv-label').all_inner_texts() and '學業性' in pg.inner_text('#modal-root .qv-grid'))
    labels = pg.locator('#modal-root .qv-label').all_inner_texts()
    ok('快速檢視不列沒填的欄位', '法定代理人' in labels and '學生電話' not in labels and '—' not in pg.inner_text('#modal-root .qv-grid'), labels)
    pg.evaluate("closeModal()")

    # v1.8：課表課程名稱放大
    pg.evaluate("DATA.schedules[0].periods[0].days[0] = '學習策略\\n王小明'; setTab('schedule')")
    cn = pg.locator('#content .sched-course').first
    ok('課程名稱放大加粗', cn.inner_text() == '學習策略' and pg.evaluate("parseFloat(getComputedStyle(document.querySelector('.sched-course')).fontSize)") > 12, cn.inner_text())
    ok('課程下方仍列學生', '王小明' in pg.locator('#content .sched-cell.filled').first.inner_text())

    # v1.8：課表卡片、列印表頭、成績表說明與學期、請購民國年、欄位名稱（2026-11-30 第四批）
    pg.evaluate("setTab('schedule')")
    sb = [x.strip() for x in pg.locator('#content .sched-card').first.locator('.panel-head button').all_inner_texts()]
    ok('課程分組卡片：「編輯課表名稱」「列印課程分組」', sb == ['編輯課表名稱', '列印課程分組'], sb)
    tb = [x.strip() for x in pg.locator('#content .sched-card:has(.plan-badge:text-is("教師課表"))').first.locator('.panel-head button').all_inner_texts()]
    ok('教師課表卡片：「編輯課表名稱」「列印教師課表」', tb == ['編輯課表名稱', '列印教師課表'], tb)
    ok('沒有「新增節次」', pg.locator('#content button:has-text("新增節次")').count() == 0 and pg.evaluate("typeof addPeriod") == 'undefined')
    sid1 = pg.evaluate('DATA.schedules[0].id')
    pg.locator('#content .sched-card').first.locator('button:text-is("編輯課表名稱")').click()
    pg.fill('#sched-form input[name=title]', '資源班課程分組'); pg.click('#modal-root button:text-is("儲存")')
    ok('編輯課表可改標題', pg.evaluate(f"DATA.schedules.find(s => s.id === '{sid1}').title") == '資源班課程分組')
    hd = pg.evaluate("(() => { DATA.settings.schoolName = '測試高中'; return [schedPrintHeading('測試高中', '資源班課程分組'), schedPrintHeading('測試高中', '115學年度第1學期資源班課程分組')]; })()")
    term = pg.evaluate('printTermLabel()')
    ok('課表列印表頭一列，標題已有學年度時不重複', hd == [f'測試高中　{term}　資源班課程分組', '測試高中　115學年度第1學期資源班課程分組'], hd)
    with pg.expect_popup() as pop:
        pg.evaluate(f"exportSchedulePDF('{sid1}')")
    w = pop.value; w.wait_for_load_state('load')
    ok('列印只有一列表頭', w.locator('h1').count() == 1 and w.locator('h2').count() == 0 and term in w.inner_text('h1'), w.inner_text('h1'))
    w.close()
    pg.evaluate("DATA.schedules.push({id: 'sch_del', title: '刪除用', schedType: 'group', periods: []}); renderSchedule(); openScheduleModal('sch_del')")
    pg.click('#modal-root button:text-is("刪除整份課表")')
    ok('編輯課表可刪除整份', not pg.evaluate("DATA.schedules.some(s => s.id === 'sch_del')") and not pg.inner_text('#modal-root').strip())
    pg.evaluate("DATA.gradeRecords.push({id: 'g_i', year: currentTerm().year, semester: currentTerm().sem === '2' ? '下' : '上', subject: '說明測試', teacher: '林老師', examCount: 3, dailyWeight: 40, examWeight: 60, entries: []}); UI.gradeYear = null; setTab('grades')")
    pg.evaluate("DATA.gradeRecords.find(r => r.id === 'g_i').grade = '二'; renderGrades()")
    info = pg.locator('#content .grade-card:has-text("說明測試") h4 .hint').inner_text()
    ok('成績表標題旁列年級・教師・次數・比重', info == '二年級・林老師・定期 3 次・日常 40%／評量 60%', info)
    pg.evaluate("Object.assign(DATA.gradeRecords.find(r => r.id === 'g_i'), {examCount: 2, dailyWeight: 30, examWeight: 70}); openEntryModal('g_i')")
    ok('成績視窗只列要考的次數', pg.locator('#entry-form input[name=exam3]').count() == 0 and pg.locator('#entry-form input[name=exam2]').count() == 1)
    eb = pg.locator('#entry-form .eyebrow').all_inner_texts()
    ok('成績視窗標題標出該表比重', '日常考查 30%' in eb and '定期評量 70%' in eb, eb)
    tip = pg.get_attribute('#entry-form .eyebrow:has-text("定期評量")', 'title')
    ok('公式提示依該表設定', '2 次合計 ÷ 2' in tip and '0.7' in tip and '40%' not in pg.inner_text('#modal-root'), tip)
    ok('定期評量提示「未考以 0 分計」', pg.get_attribute('#entry-form input[name=exam1]', 'placeholder') == '未考以 0 分計')
    pg.evaluate("closeModal()")
    pg.evaluate("openGradeSheetModal('g_i')")
    opts = pg.locator('#sheet-form select[name=semester] option').all_inner_texts()
    ok('學期是上／下學期下拉', opts == ['上學期', '下學期'], opts)
    ok('編輯成績表有年級下拉', pg.locator('#sheet-form select[name=grade] option').all_inner_texts() == ['（未填）', '一年級', '二年級', '三年級', '跨年級'])
    mg = pg.evaluate("""(() => { const recs = [{id:'m1', semester:'一下'}, {id:'m2', semester:'二上學期'}, {id:'m3', semester:'上學期'}, {id:'m4', semester:'暑期'}];
        recs.forEach(r => DATA.gradeRecords.push(Object.assign({year:'110', subject:'遷移', entries:[]}, r))); migrateData();
        const out = recs.map(r => { const x = DATA.gradeRecords.find(y => y.id === r.id); return x.grade + '/' + x.semester; });
        DATA.gradeRecords = DATA.gradeRecords.filter(r => !r.id.startsWith('m')); return out; })()""")
    ok('舊學期別拆成年級與學期，無法辨識的保留', mg == ['一/下', '二/上', '/上', '/暑期'], mg)
    pg.evaluate("closeModal(); DATA.gradeRecords.find(r => r.id === 'g_i').semester = '暑期'; openGradeSheetModal('g_i')")
    ok('無法辨識的學期照舊保留為選項', pg.input_value('#sheet-form select[name=semester]') == '暑期')
    pg.evaluate("closeModal(); DATA.gradeRecords = DATA.gradeRecords.filter(r => r.id !== 'g_i')")
    pg.evaluate("UI.budgetYear = '115'; setTab('budget')")
    pg.locator('#content .budget-table-card:has-text("測試經費") button:text-is("＋ 新增請購")').click()
    ok('新增請購日期為民國年', re.fullmatch(r'1\d\d/\d\d/\d\d', pg.input_value('#purchase-form .roc-text')), pg.input_value('#purchase-form .roc-text'))
    pg.fill('#purchase-form .roc-text', '115/05/21'); pg.locator('#purchase-form .roc-text').dispatch_event('change')
    pg.fill('#purchase-form input[name=amount]', '10'); pg.select_option('#purchase-form select[name=rowId]', index=0)
    pg.click('#modal-root button:text-is("儲存")')
    pd = pg.evaluate("DATA.budgetTables.find(t => t.id === 'tbl_t').rows.flatMap(r => r.purchases || []).map(x => x.date)")
    ok('民國年日期存成西元', '2026-05-21' in pd, pd)
    rid0 = pg.evaluate("DATA.budgetTables.find(t => t.id === 'tbl_t').rows.find(r => (r.purchases||[]).some(x => x.date === '2026-05-21')).id")
    pg.evaluate(f"openRowModal('tbl_t', '{rid0}')")
    rt = pg.locator('#purchase-list .roc-text').all()
    ok('項目視窗的請購日期也是民國年', len(rt) > 0 and any(x.input_value() == '115/05/21' for x in rt))
    t0 = [x for x in rt if x.input_value() == '115/05/21'][0]
    t0.fill('115/06/01'); t0.dispatch_event('change')
    pg.click('#modal-root button:text-is("儲存")')
    pd = pg.evaluate(f"DATA.budgetTables.find(t => t.id === 'tbl_t').rows.find(r => r.id === '{rid0}').purchases.map(x => x.date)")
    ok('項目視窗改日期會存回', '2026-06-01' in pd and not any(k.startswith('pdate') for k in pg.evaluate(f"Object.keys(DATA.budgetTables.find(t => t.id === 'tbl_t').rows.find(r => r.id === '{rid0}'))")), pd)
    pg.evaluate("setTab('students')"); pg.evaluate(f"openStudentModal('{sid0}')")
    lb = pg.locator('#modal-root label').all_inner_texts()
    ok('欄位名稱：學生手機、法定代理人、代理人電話', '學生手機' in lb and '法定代理人' in lb and '代理人電話' in lb and not any('/' in x for x in lb), [x for x in lb if '/' in x])
    pg.evaluate("closeModal()")

    # v1.8：經費卡片欄寬一致
    pg.evaluate("""DATA.budgetTables.push({id: 'tbl_w1', year: '115', title: '欄寬甲', planLabel: '其他經費', rows: [{id: 'w1', item: '業務費', name: '短', budget: 1, notes: ''}]},
        {id: 'tbl_w2', year: '115', title: '欄寬乙', planLabel: '其他經費', rows: [{id: 'w2', item: '業務費', name: '很長很長很長很長的經費項目名稱', budget: 123456789, notes: '很長的運用情形說明文字很長的運用情形說明文字'}]});
        DATA.budgetTables.filter(t => t.id.startsWith('tbl_w')).forEach(recalcTableTotal); UI.budgetYear = '115'; setTab('budget')""")
    ws = pg.evaluate("""['欄寬甲','欄寬乙'].map(n => [...document.querySelectorAll('.budget-table-card')].find(c => c.textContent.includes(n)).querySelectorAll('thead th')).map(ths => [...ths].map(th => Math.round(th.getBoundingClientRect().width)))""")
    ok('上下經費卡片欄寬一致', ws[0] == ws[1], ws)
    pg.evaluate("DATA.budgetTables = DATA.budgetTables.filter(t => !t.id.startsWith('tbl_w'))")

    # v1.8：按鈕寫明對象、移除批次匯出程式
    src = HTML.read_text(encoding='utf-8')
    vague = re.findall(r'>(刪除整份|刪除|一鍵同步|匯出|＋ 新增|清空|展開)</button>', src)
    ok('原始碼沒有籠統的按鈕名稱', not vague, vague)
    ok('批次匯出 IEP 程式已移除', 'openBatchIEPModal' not in src and 'exportBatchIEP' not in src)

    # v1.8：新增課表合併、卡片新增鈕為綠色
    pg.evaluate("setTab('schedule')")
    tb2 = pg.locator('#content .topbar-actions button')
    ok('分組課表頁只有一個綠色「＋ 新增課表」', tb2.all_inner_texts() == ['＋ 新增課表'] and 'btn-primary' in tb2.first.get_attribute('class'), tb2.all_inner_texts())
    n0 = pg.evaluate('DATA.schedules.length')
    tb2.first.click()
    exp = pg.evaluate("newScheduleTitle('group')")
    ok('預設名稱帶學年度學期', pg.input_value('#new-sched-form input[name=title]') == exp and '學年度' in exp, exp)
    pg.check('#new-sched-form input[value=teacher]')
    ok('切換類型時預設名稱跟著換', pg.input_value('#new-sched-form input[name=title]').endswith('教師課表'))
    pg.click('#modal-root button:text-is("儲存")')
    last = pg.evaluate('DATA.schedules[DATA.schedules.length - 1]')
    ok('新增教師課表 7 節', pg.evaluate('DATA.schedules.length') == n0 + 1 and last['schedType'] == 'teacher' and len(last['periods']) == 7, last['title'])
    ok('新增課表不再用 prompt', not any(t == 'prompt' for t, _ in msgs))
    pg.evaluate("DATA.schedules.pop(); UI.budgetYear = '115'; setTab('budget')")
    ok('卡片上的按鈕一律白色', pg.locator('#content .budget-table-card .panel-head .btn-primary').count() == 0)
    pg.locator('#content .budget-table-card button:text-is("＋ 新增請購")').first.click()
    opt = pg.locator('#purchase-form select[name=rowId] option').all_inner_texts()
    ok('經費項目選單只列名稱', opt and not any('餘額' in o or '（' in o for o in opt), opt)
    pg.evaluate("closeModal()")

    # v1.8：學生編輯視窗與學籍異動精簡
    pg.evaluate("setTab('students')"); pg.evaluate(f"openStudentModal('{sid0}')")
    secs = pg.locator('#modal-root .form-section-head').all_inner_texts()
    ok('「備註」「未來發展」併成「其他」', '其他' in secs and '備註' not in secs and '未來發展' not in secs, secs)
    mt = pg.inner_text('#modal-root')
    _app = HTML.read_text(encoding='utf-8').split('-->', 1)[1]   # 跳過檔頭的更新摘要
    ok('沒有「無則免填」「（選填）」', '無則免填' not in _app and '（選填）' not in _app)
    pg.evaluate("closeModal()")
    ok('勾選框為「顯示已封存學生」', pg.locator('#content label:has-text("顯示已封存學生")').count() == 1 and '歷屆' not in pg.inner_text('#content'))

    # v1.8：經費視窗用詞
    pg.evaluate("UI.budgetYear = '115'; setTab('budget'); openTableModal('tbl_t')")
    pl = pg.locator('#modal-root label').all_inner_texts()
    ok('編輯計畫：「年度」「已完成結報」不帶括號說明', '年度' in [x.strip() for x in pl] and any(x.strip() == '已完成結報' for x in pl), pl)
    pg.evaluate("closeModal(); openRowModal('tbl_t', DATA.budgetTables.find(t => t.id === 'tbl_t').rows[0].id)")
    rl = [x.strip() for x in pg.locator('#modal-root label').all_inner_texts()]
    ok('經費項目：「預算數」「餘額」「運用情形」', '預算數' in rl and '餘額' in rl and '運用情形' in rl, rl)
    pg.evaluate("closeModal()")
    ok('結報日期提醒程式已移除', 'dueDate' not in HTML.read_text(encoding='utf-8'))

    # v1.8：特教類別／程度併成一欄
    pg.evaluate("DATA.students[0].category = '學習障礙'; DATA.students[0].condition = '學業性'; setTab('students')")
    heads = pg.locator('#content table.student-roster thead th').all_inner_texts()
    ok('欄位「特教類別／障礙程度」、沒有「症狀」', '特教類別／障礙程度' in heads and not any('症狀' in h for h in heads), heads)
    cell = pg.locator('#content table.student-roster tbody tr').first.locator('td').nth(3)
    ok('欄位「班級／學號」、沒有「座號」「學號」單獨欄位', '班級／學號' in heads and '學號' not in heads and not any('座號' in h for h in heads), heads)
    ok('「法定代理人／電話」在「畢業國中／入學管道」之後', heads.index('法定代理人／電話') == heads.index('畢業國中／入學管道') + 1, heads)
    pg.evaluate("DATA.students[0].parentName = '王大明'; DATA.students[0].parentPhone = '0933-111-222'; renderStudents()")
    pc = pg.locator('#content table.student-roster tbody tr').first.locator('td').nth(5)
    ok('代理人在上、電話以淺色小字在下', pc.inner_text().splitlines()[0].strip() == '王大明' and pc.locator('.hint').inner_text() == '0933-111-222', pc.inner_text())
    c2 = pg.locator('#content table.student-roster tbody tr').first.locator('td').nth(1)
    ok('班級在上、學號以淺色小字在下、不顯示座號', c2.locator('b').inner_text() == pg.evaluate('DATA.students[0].class')
       and c2.locator('.hint').inner_text() == pg.evaluate('DATA.students[0].studentId') and '座號' not in c2.inner_text(), c2.inner_text())
    ok('類別在上、程度以淺色小字在下', cell.locator('.badge-cat').inner_text() == '學習障礙' and cell.locator('.hint').inner_text() == '學業性')

    # v1.8：學年度歸檔提醒（8/1～9/30 出現；下載後同一學年度不再提醒）
    at_date = """(iso) => { const R = Date, f = new R(iso + 'T10:00:00');
        window.__R = R; window.Date = class extends R { constructor(...a) { if (a.length) super(...a); else super(f.getTime()); } static now() { return f.getTime(); } }; }"""
    restore = "window.Date = window.__R"
    pg.evaluate("delete DATA.meta.archivedYear")
    pg.evaluate(at_date, '2027-07-31'); pg.evaluate('updateBackupStatus()')
    ok('7 月不顯示歸檔提醒', not pg.locator('#archive-banner').is_visible())
    pg.evaluate(restore); pg.evaluate(at_date, '2027-08-03'); pg.evaluate('updateBackupStatus()')
    ok('8 月顯示上一學年度（115）歸檔提醒', pg.locator('#archive-banner').is_visible() and '115 學年度' in pg.inner_text('#archive-banner-text'), pg.inner_text('#archive-banner-text'))
    with pg.expect_download() as dla:
        pg.click('#archive-banner button:text-is("下載歸檔備份")')
    ok('歸檔備份檔名 SEAM_115_archive.json', dla.value.suggested_filename == 'SEAM_115_archive.json', dla.value.suggested_filename)
    arc = json.loads(pathlib.Path(dla.value.path()).read_text(encoding='utf-8'))
    ok('歸檔備份是完整備份格式', arc.get('app') == 'SEAM' and 'students' in arc and arc['meta'].get('archivedYear') == '115')
    ok('下載後歸檔提醒消失', not pg.locator('#archive-banner').is_visible())
    pg.evaluate(restore); pg.evaluate("delete DATA.meta.archivedYear"); pg.evaluate(at_date, '2027-09-30'); pg.evaluate('updateBackupStatus()')
    ok('9/30 仍顯示（8 月沒開系統也收得到）', pg.locator('#archive-banner').is_visible())
    pg.evaluate(restore); pg.evaluate(at_date, '2027-10-01'); pg.evaluate('updateBackupStatus()')
    ok('10 月起不顯示', not pg.locator('#archive-banner').is_visible())
    pg.evaluate(restore); pg.evaluate('updateBackupStatus()')

    # 夜間模式
    pg.emulate_media(color_scheme='dark'); pg.reload(); pg.wait_for_load_state('load')
    ok('夜間模式跟隨電腦設定', pg.evaluate("document.documentElement.getAttribute('data-theme')") == 'dark')

    ok('沒有對外請求', not external, external)
    ok('沒有 JS 錯誤', not errs, errs)
    b.close()

passed = sum(r[0] for r in results)
for good, name, detail in results:
    print(('PASS ' if good else 'FAIL ') + name + ('' if good or detail == '' else f'  ({detail})'))
print(f'\n{passed}/{len(results)} passed  ({HTML.name})')
sys.exit(0 if passed == len(results) else 1)
