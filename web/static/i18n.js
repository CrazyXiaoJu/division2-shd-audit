/**
 * SHD-Audit Pure-Frontend Bilingual i18n Module (zh-TW / en)
 * - Zero backend changes, zero DB changes, 100% /api/bot/ backwards compatible
 * - Priority: ?lang=en|zh-TW > localStorage('shd_lang') > zh-TW (default)
 */
(function () {
    const STORAGE_KEY = 'shd_lang';

    function normalizeLang(raw) {
        if (!raw) return null;
        const s = String(raw).trim().toLowerCase();
        if (s === 'en' || s.startsWith('en-')) return 'en';
        if (s === 'zh-tw' || s === 'zh' || s.startsWith('zh-')) return 'zh-TW';
        return null;
    }

    function detectInitialLang() {
        try {
            const params = new URLSearchParams(window.location.search);
            const urlLang = normalizeLang(params.get('lang'));
            if (urlLang) return urlLang;
        } catch (_) {}
        try {
            const saved = normalizeLang(localStorage.getItem(STORAGE_KEY));
            if (saved) return saved;
        } catch (_) {}
        return 'zh-TW';
    }

    let currentLang = detectInitialLang();

    const DICT = {
        'zh-TW': {
            // Global / Navbar
            'site.subtitle': '全境封鎖2戰績稽核',
            'nav.single': '單人查詢',
            'nav.batch': '批次掃描',
            'nav.report': '舉報／申訴',
            'nav.auth': '本機驗證',
            'nav.weights': '判斷標準',
            'nav.admin_logged_in': '管理員後台',
            'nav.admin_entry': '管理員入口',
            'nav.admin_short': '後台',
            'nav.detecting': '檢測中',
            'nav.online': '運作中',
            'nav.degraded': '部分異常',
            'nav.offline': '離線',
            'nav.verifying': '驗證中',
            'nav.unverified': '未驗證',
            'nav.channels_title': '服務通道狀態',
            'nav.channels_online_suffix': '在線',
            'nav.channels_empty': '尚無通道資訊',
            'nav.channel_n': '節點 {n}',
            'nav.channel_n_region': '節點 {n} · {region}',
            'nav.region_JP': '日本',
            'nav.region_TW': '台灣',
            'nav.region_SG': '新加坡',
            'nav.region_HK': '香港',
            'nav.region_KR': '韓國',
            'nav.region_US': '美國',
            'nav.region_EU': '歐洲',
            'nav.channel_online': '線上',
            'nav.channel_offline': '異常',
            'nav.go_auth': '前往本機驗證設定 →',
            'nav.discord_login': 'Discord登入',
            'nav.theme_light': '切換為淺色模式',
            'nav.theme_dark': '切換為深色模式',
            'nav.mobile_theme_light': '切換淺色模式',
            'nav.mobile_theme_dark': '切換深色模式',
            'nav.lang_switch_title': '切換語言 (繁體中文 / English)',
            'anna.bar_status': 'A.N.N.A. // 已連線至叛變特工網絡',
            'anna.bar_exit': '切換回 [國土戰略局網絡]',
            'anna.overlay_warn': '警告：偵測到叛變特工訊號',
            'anna.overlay_sub': 'A.N.N.A. 正在接管ISAC終端連線...',
            'anna.overlay_skip': '點擊略過',
            'banner.maintenance': '目前全部通道離線，暫時僅供查詢歷史紀錄',
            'banner.partial_offline': '部分通道離線，服務仍可正常使用',
            'banner.all_offline': '目前全部通道離線，暫時僅供查詢歷史紀錄',
            'footer.disclaimer': '非官方聲明：本專案為非官方開源專案，與Ubisoft Entertainment及Massive Entertainment無任何合作或從屬關係，所有遊戲名稱、商標與原始統計資料權利均歸原廠所有',
            'footer.disclaimer_2': '資料來源與署名：遊戲戰績與目標掉落資料彙整自Ubisoft公開統計與 Data: ProtoTrack.gg（https://prototrack.gg/）',
            'footer.docs': '判斷標準',
            'footer.opensource': '本專案已於GitHub開放原始碼：',
            'footer.contact': '製作者聯絡方式：',
            'footer.issues': '問題回報／建議：',
            'about.diff_spec_label': '專精擊殺：',
            'about.diff_spec_val': 'Ubisoft 只提供原版三專精（爆破專家、精準射手、生存專家）的擊殺數；機槍手、技師、烈焰只有切換次數，未提供擊殺數',
            'about.diff_wpn_label': '武器分類：',
            'about.diff_wpn_val': '突擊步槍、輕機槍、步槍、射手步槍目前沒有擊殺數據，僅列出霰彈槍、衝鋒槍、手槍與固定機槍',
            'about.diff_gs_label': '裝備分數：',
            'about.diff_gs_val': 'Lv.40 後官方已停用（固定為 0），戰報已隱藏',
            'about.diff_fac_label': '四大陣營名稱：',
            'about.diff_fac_val': '部分第三方平台的陣營對應與遊戲內不同，本站依遊戲內實際陣營顯示（黑色獠牙、真實之子、流亡者、鬣狗）',
            'about.diff_pt_label': '總遊玩時數：',
            'about.diff_pt_val': '採計含白宮、安全屋與大廳的總上線時數，會略高於 PvE + 暗區 + 衝突戰的實戰時數加總',
            'changelog.tab': '更新日誌',
            'changelog.title': '系統更新日誌',
            'claim.confirm_name': '確認名稱',
            'changelog.v220_1': '新增近期活躍區間快照與時間軸監測架構（Smart Deduplication 防重複寫入）',
            'changelog.v220_2': '升級白名單申訴流程：需透過 Discord 登入與本人 Ubisoft 帳號綁定驗證',
            'changelog.v220_3': '新增背景低優先序輪詢與白名單隨機抽檢排程（全參數環境變數化）',
            'changelog.v220_4': '收斂公開 /health 健康端點遙測資訊並修復中英文介面翻譯細節',
            'changelog.v200_1': '新增Discord登入與特工檔案綁定系統',
            'changelog.v200_2': '戰績頁新增自訂稱號特效入口與自助解除綁定',
            'changelog.v200_3': '全面開放名稱與稱號特效（每人最多自訂3組稱號）',
            'changelog.v200_4': '分流通道擴充至12個並支援自動輪詢驗證',
            'changelog.v200_5': '風險計分權重升級：新增異常經驗值增速偵測與極端刷分覆寫判定',
            'changelog.v200_6': '導覽列與綁定視窗版面優化與多項細節修復',
            'changelog.v100_1': 'UI優化及自定義稱號功能發布',
            'changelog.v100_2': '新增每日與每週掉落訊息',
            'changelog.v100_3': '增加英文介面支援',
            'changelog.v100_4': '分流通道擴充至9個',
            'changelog.close': '關閉',
            'admin_login.title': '管理員登入',
            'admin_login.desc': '請輸入站長主金鑰或管理員專屬特定金鑰以登入審核後台（連續輸入錯誤5次將鎖定15分鐘）',
            'admin_login.placeholder': '輸入管理員特定金鑰',
            'admin_login.submit': '登入管理後台',
            'admin_login.err_failed': '登入失敗',
            'admin_login.err_invalid': '管理員金鑰錯誤或無效，請重新檢查',
            'admin_login.err_locked': '連續輸入錯誤次數過多，已鎖定15分鐘後再試',
            'admin_login.success': '登入成功！',
            'admin.title': '社群舉報審核與認證名單管理後台',
            'admin.stat_pending': '待審案件：',
            'admin.stat_unit': '筆',
            'admin.stat_verified': '已認證名單：',
            'admin.btn_check_names': '一鍵檢查改名狀態',
            'admin.btn_refresh': '重新整理',
            'admin.btn_logout': '登出',
            'admin.tab_reviews': '⚖️ 舉報審核與名單管理',
            'admin.tab_titles': '🏅 專屬稱號',
            'admin.tab_logs': '📋 團隊操作稽核日誌',
            'admin.tab_keys': '🔑 金鑰管理與流量監控',
            'admin.queue_title': '訪客舉報審核佇列',
            'admin.manual_title': '手動建檔／編輯已認證紀錄（黑名單／白名單）',
            'admin.lbl_agent': 'Ubisoft特工ID *',
            'admin.ph_agent': '輸入特工名稱',
            'admin.lbl_plat': '平台',
            'admin.lbl_type': '認證分類 *',
            'admin.opt_cheater': '確認作弊者 (confirmed_cheater)',
            'admin.opt_companion': '確認外掛同夥 (cheater_companion)',
            'admin.opt_watchlist': '社群觀察名單 (watchlist)',
            'admin.opt_clean': '認證白名單 (verified_clean)',
            'admin.lbl_sig': '審核簽署（自動帶入，唯讀）',
            'admin.lbl_date': '驗證日期 *',
            'admin.lbl_pid': 'Profile ID（選填，留白自動查詢）',
            'admin.ph_pid': 'UUID（有連線時可留白）',
            'admin.lbl_urls': '公開佐證連結（每行一個http/https網址）',
            'admin.lbl_summary': '管理員公開備註（將顯示於查詢頁認證卡片）',
            'admin.ph_summary': '例如：2026/11實戰錄影確認自瞄鎖頭與穿牆，或已通過人工檢視確認清白',
            'admin.btn_save_record': '儲存認證建檔',
            'admin.verified_title': '已認證名單（黑名單／白名單）與歷史名稱追蹤',
            'admin.logs_title': '團隊操作稽核日誌（不可竄改）',
            'admin.logs_desc': '只增不改（Append-only），完整記錄每位管理員與審核員的核准、駁回、建檔、撤銷、初審備註、金鑰與權重變更',
            'admin.btn_reload': '重新載入',
            'admin.ph_actor': '依操作者簽名篩選（如：TiM、站長）',
            'admin.opt_all_actions': '全部動作類型',
            'admin.btn_filter': '套用篩選',
            'admin.ct_title': '頒發永久專屬稱號',
            'admin.ct_desc': '永久綁定Ubisoft_profile_id，查詢結果與PNG戰報將優先顯示自定義稱號及特殊名字風格',
            'admin.ct_target': '玩家ID或Ubisoft UUID *',
            'admin.ct_ph_target': '輸入玩家ID（或直接貼UUID）',
            'admin.ct_text': '稱號文字 *',
            'admin.ct_ph_text': '例：🛠️ 先鋒測試員',
            'admin.ct_style': '徽章配色',
            'admin.ct_note': '頒發說明（點擊／懸停稱號氣泡顯示）',
            'admin.ct_ph_note': '例：感謝協助測試與戰績系統回報',
            'admin.ct_submit': '頒發稱號',
            'admin.ct_list_title': '已頒發永久專屬稱號清單',
            'admin.mon_title': '站長專屬：系統運行與快取狀態監控',
            'admin.mon_weekly_test': '立即發送測試週報',
            'admin.mon_refresh': '刷新狀態',
            'admin.mon_status': '系統狀態',
            'admin.mon_cached': '快取特工總數',
            'admin.mon_mem': '記憶體佔用 (RSS)',
            'admin.mon_cred': '憑證剩餘時間',
            'admin.keys_title': '站長專屬：特定審核金鑰發放／撤銷',
            'admin.keys_test_alert': '測試告警通知',
            'admin.keys_ph_label': '內部備註（例如：TiM試用金鑰）',
            'admin.keys_ph_sig': '專屬簽名（留白沿用備註，如：TiM）',
            'admin.keys_submit': '產生金鑰',
            'admin.keys_reveal_warn': '⚠️ 此特定金鑰明文僅顯示一次，關閉後無法再查詢，請立即複製交給對方：',
            'admin.keys_copy': '複製金鑰',
            'admin.empty_reports': '目前尚無訪客舉報案件',
            'admin.empty_verified': '目前尚無已認證紀錄',
            'admin.empty_logs': '目前尚無符合條件的操作稽核日誌',
            'admin.err_load': '載入失敗：',
            'admin.copied_key': '已複製特定金鑰至剪貼簿！',
            'admin.confirm_revoke_key': '確定要立即停用並撤銷這組特定金鑰嗎？對方將立即失去後台權限',
            'admin.confirm_revoke_rec': '確定要撤銷並移除此筆社群認證紀錄嗎？',
            'admin.confirm_revoke_title': '確定要移除永久專屬稱號「{t}」嗎？',

            // Index Page
            'index.title': 'SHD-Audit｜全境封鎖2戰績稽核系統',
            'index.heading': '特工戰績查詢與數據稽核',
            'index.subheading': '直連Ubisoft官方戰績，依防誤判過濾與四項主要判斷標準計算風險評分',
            'index.input_placeholder': '輸入Ubisoft特工ID（支援PC / PSN / Xbox）',
            'index.plat_auto': '自動偵測',
            'index.plat_uplay': 'PC (Ubisoft)',
            'index.plat_psn': 'PlayStation (PSN)',
            'index.plat_xbl': 'Xbox (XBL)',
            'index.btn_submit': '立即查詢',
            'index.recent_label': '最近查詢：',
            'index.clear_recent': '清除紀錄',
            'index.cleared_recent': '已清除本機最近查詢紀錄',
            'index.cloud_hint': '公開免登入查詢已啟用，直連Ubisoft官方統計，戰績每4小時自動更新（亦可手動刷新）',
            'index.loading_ring_shd': 'SHD CORE // ISAC戰術核心掃描',
            'index.loading_ring_anna': 'ANNA CORE // 叛變網路戰術解析',
            'index.loading_bar_shd': 'ISAC // SHD戰術數據分析',
            'index.loading_bar_anna': 'ANNA // 叛變網路戰術解析',
            'index.loading_target': '目標特工：',
            'index.loading_stage_1': '正在解析特工識別碼...',
            'index.loading_stage_2': '正在連線取得官方戰績數據...',
            'index.loading_stage_3': '正在執行四項判斷標準與過濾運算...',
            'index.loading_stage_4': '正在比對社群紀錄並彙整報告...',
            'index.loading_stage_done': '稽核完成',
            'index.err_title': '查詢失敗',
            'index.btn_refresh': '更新最新戰績',
            'index.btn_refreshing': '更新中...',
            'index.btn_report': '舉報此特工',
            'index.btn_copy_md': '複製Discord報告',
            'index.btn_export_png': '生成戰報圖片',
            'index.btn_exporting_png': '生成中...',
            'index.btn_titles_catalog': '18項稱號說明',
            'index.prev_names': '曾用名:',
            'index.status_label': '資料時間：',
            'index.status_live': '即時更新',
            'index.status_cached': '近期紀錄',
            'index.status_stale': '歷史快取',
            'index.risk_total': '綜合風險評分',
            'index.tracks_heading': '四項主要判斷標準',
            'index.tracks_link': '檢視門檻標準 ➔',
            'index.tab_pr': '玩家數據排行對比',
            'index.tab_delta': '近期活躍紀錄',
            'index.pr_sample': '對比 {n} 名正常特工',
            'index.pr_note': '※ 僅與同平台正常玩家樣本（總時數≥30h）比對；白線為中間水準、黃線為前5%高手門檻，此區不計入風險評分',
            'index.pr_higher_than': '高於 {pr}% 玩家',
            'index.pr_median_ratio': '中間水準 {ratio} 倍',
            'index.pr_median': '中間水準：{val}',
            'index.pr_top5': '前5% 門檻：{val}',
            'index.delta_empty': '尚無近期活躍區間資料',
            'index.delta_title': '近期活躍紀錄',
            'index.delta_hours': '近期新增時數',
            'index.delta_hs': '近期每小時爆頭',
            'index.delta_hs_sub': '區間總量平均',
            'index.delta_help_btn': '數據怎麼算',
            'index.delta_help_title': '近期活躍紀錄如何計算？',
            'index.delta_help_aria': '近期活躍紀錄如何計算？',
            'index.delta_help_close_aria': '關閉說明視窗',
            'index.delta_help_b1_label': '計算區間：',
            'index.delta_help_b1_text': '從這個帳號第一次在站上被查到開始記錄後，一直累算到現在的總平均，不是單一場的爆發，也不是整個生涯的平均',
            'index.delta_help_b2_label': '波動因素：',
            'index.delta_help_b2_text': '期間如果有玩心碎者、霰彈、精準流派，或活動期間特定刷法，甚至只是某幾天打比較高，平均都容易被拉上去',
            'index.delta_help_b3_label': '明細權限：',
            'index.delta_help_b3_text': '詳細紀錄僅供帳號本人、管理員查閱',
            'index.delta_kills': '近期每小時擊殺',
            'index.details_toggle': '展開完整戰鬥統計與原始API數據（帳號資訊 · 戰鬥紀錄 · 戰鬥分析 · JSON）',
            'index.details_account': '帳號資訊',
            'index.details_combat': '戰鬥紀錄',
            'index.details_analysis': '戰鬥分析',
            'index.details_json': '原始API JSON數據',
            'index.copy_json': '複製JSON',
            'index.collapse_tags': '收合',
            'index.expand_tags_title': '展開顯示全部 {n} 個稱號',
            'index.collapse_tags_title': '收合其餘稱號',
            'index.key_metric': '關鍵數值',
            'index.risk_clean_label': '正常 (CLEAN)',
            'index.risk_clean_desc': '各項數據都在正常範圍內',
            'index.risk_watch_label': '數據偏高 (WATCHLIST)',
            'index.risk_watch_desc': '單項表現突出，常見於頂尖老手或農夫',
            'index.risk_susp_label': '數據異常 (SUSPICIOUS)',
            'index.risk_susp_desc': '單項大幅超標或多項指標偏離常態，建議人工覆核',
            'index.risk_high_label': '高風險 (HIGH_RISK)',
            'index.risk_high_desc': '觸發極端統計門檻或多項異常特徵',
            'index.risk_whitelist_label': '認證白名單',
            'index.risk_whitelist_desc': '經人工／實戰覆核排除',
            'index.toast_whitelist': '[ISAC] 檔案核驗通過：已登錄至國土戰略局白名單',
            'index.toast_emp': '{prefix} 警告：偵測到高度異常特工訊號',
            'index.toast_refreshed': '已取得最新Ubisoft戰績數據！',
            'index.toast_cooldown': '剛剛已更新，請於 {sec} 秒後再試',
            'index.toast_stale': '雲端憑證暫時維護中，已保留顯示歷史快取',
            'index.toast_png_copied': '已複製PNG戰報圖片至剪貼簿（可直接Ctrl+V貼上Discord），並同步下載PNG！',
            'index.toast_png_copied_only': '已複製PNG戰報圖片至剪貼簿（可直接Ctrl+V貼上Discord）！',
            'index.toast_png_copy_unsupported': '目前瀏覽器不支援剪貼簿圖片寫入，請改用「下載圖片」',
            'index.toast_png_downloaded': '已下載PNG戰報圖片（可直接上傳至Discord）！',
            'index.png_modal_title': '戰報圖卡預覽',
            'index.png_mode_full': '📋 完整戰報卡',
            'index.png_mode_card': '🪪 特工名片卡',
            'index.png_mode_switching': '切換圖卡中...',
            'index.png_btn_copy': '複製圖片',
            'index.png_btn_download': '下載圖片',
            'index.toast_md_copied': '已成功複製繁體中文Discord報告！',
            'index.btn_refreshing': '更新中...',
            'index.btn_generating_png': '生成中...',
            'index.toast_cooldown_short': '剛剛已更新，請稍後再試',
            'index.toast_refresh_failed': '更新失敗，已保留目前顯示之戰績',
            'index.toast_refresh_error': '更新失敗: {msg}',
            'index.toast_cb_reset': '已解除熔斷',
            'index.toast_cb_failed': '解除熔斷失敗: {msg}',
            'index.toast_json_copied': '已複製完整JSON',
            'index.toast_copy_failed': '複製失敗',
            'index.toast_no_report_png': '請先查詢一位特工再生成戰報圖片',
            'index.toast_png_failed': '生成戰報圖片失敗: {msg}',
            'index.toast_copy_manual': '複製至剪貼簿失敗，請手動複製',
            'index.toast_recent_cleared': '已清除本機最近查詢紀錄',
            'index.btn_copy_link': '複製結果連結',
            'index.toast_link_copied': '已複製查詢結果連結！',
            'index.delta_vs_days': '較 {days} 天前：{parts}',
            'index.delta_vs_day_one': '較1天前：{parts}',
            'index.delta_vs_prev': '較上次紀錄：{parts}',
            'index.delta_kills_unit': '+{val} 擊殺',
            'index.tip_playtime': '直連Ubisoft官方遊戲內API，僅計算特工實際在線遊玩時數，不含主選單、角色畫面或主機掛機時間；因此通常會低於PS5／Xbox系統或Ubisoft Connect顯示的總啟動時數',
            'index.tip_hs': '以「總爆頭命中 ÷ 總武器命中」與「總爆頭數 ÷ 實際在線時數」直接計算，不同第三方查詢平台若採用不同分母（例如總擊殺數或主機總時數）換算，數值自然會有落差；本站計算方式皆公開於評分規則頁',
            'index.tip_crit': '反映API紀錄的歷史實戰暴擊統計，會受未命中子彈、技能流派與早期過渡裝備影響，並非角色配裝面板當下的暴擊機率（CHC）',
            'index.tip_hsk': '以「總爆頭擊殺數 ÷ 總NPC擊殺數」計算，若其他平台混用爆頭命中數或不同統計欄位換算，可能出現偏高或異常比例',
            'index.tip_body_hits': '總身體命中：{bodyHits}（武器總命中 − 爆頭命中）\n每小時身體命中：{bodyHitsPerHour} /h（總身體命中 ÷ 總遊玩時數）\n\nUbisoft API 未提供獨立身體命中欄位，此數值由武器總命中扣除爆頭命中反推；若異常偏高多半來自氧化劑／技能跳傷，不單獨作為外掛判定依據。',
            'index.tip_xp': '【統計口徑與換算基準】\n• 1個SHD等級 = 70萬XP\n• Open World XP僅統計開放世界活動；高峰大廈（The Summit）及各類獨立副本／模式通常不計入開放世界經驗（除非玩家有加入戰隊才會反映在戰隊經驗中，且戰隊經驗為在隊期間累計，不與開放世界經驗直接相加），因此玩家實際手錶等級可能高於換算值，也不會因此被誤判異常\n\n【官方加倍活動上限】\n• 官方3× / 5× SHD經驗活動每次皆設有「單帳號最多1,000個SHD等級（7億XP）」的加成上限，達標即停止加倍\n• 專精3× 與季票2×/5× 皆不計入開放世界／SHD經驗\n\n【2026年官方SHD加倍活動參考（持續更新）】\n• 2026年3月上旬（3/4該週）：5× SHD經驗活動（10週年期間，上限1,000等 / 7億XP）\n• 2026年4月下旬（4/23該週）：3× SHD經驗活動（上限1,000等 / 7億XP）\n• 2026年7月中旬（7/14該週）：3× SHD經驗活動（上限1,000等 / 7億XP）\n※ 排除項：2026/08/11–08/27為季票經驗加倍、2026/11月底為專精3× 經驗，均不計入SHD經驗；Y8S4截至2026/12/11尚未開放SHD加倍活動',
            'index.t2_no_clan_note': '無戰隊經驗紀錄，高峰大廈與部分獨立副本經驗無法由外部API觀測',
            'index.t2_farmer_note': '傳奇難度控制點、多政令組隊或經驗加倍活動皆可能拉高均值；若其他三項為0分則屬正常波動範圍，可能是高強度農夫型玩家，建議搭配其他數據作為參考',
            'loot.title': '今日戰鬥升級目標掉落',
            'loot.weekly_missions': '本週任務 & 今日掉落',
            'loot.caches': '原型箱子',
            'loot.gear_cache': '裝備箱',
            'loot.weapon_cache': '武器箱',
            'loot.schematic_caches': '原型設計圖箱',
            'loot.talent_schematics': '天賦設計圖',
            'loot.attribute_schematics': '屬性設計圖',
            'loot.appearances': '出現 {n} 次',
            'loot.days_ago_short': '{n} 天前',
            'loot.today_short': '今日',
            'loot.days_ago': '上次出現 {n} 天前',
            'loot.today': '今日剛出現',
            'loot.source': '資料來源：',
            'loot.updated': '更新：',
            'loot.reset_countdown': '距離下次重置 {hhmmss}（每日16:00 UTC+8）',
            'loot.share_png': '分享圖片',
            'loot.copy_text': '複製文字',
            'loot.generating_png': '產圖中…',
            'loot.toast_text_copied': '已複製目標掉落文字報告',
            'loot.toast_copy_failed': '複製失敗，請手動選取複製',
            'loot.toast_png_failed': '產生分享圖失敗：{msg}',
            'loot.png_modal_title': '目標掉落圖卡預覽',
            'loot.meta_badge': '★ 熱門',
            'loot.priority_badge': '優先',
            'loot.priority_tip': 'ProtoTrack.gg標記之「優先目標掉落」（熱門或高價值刷裝目標）',
            'loot.mode_escalation': '戰鬥升級',
            'loot.mode_standard': '一般掉落',
            'loot.title_standard': '今日全區目標戰利品',
            'loot.zone_dc': '華盛頓 D.C.',
            'loot.zone_ny': '紐約',
            'loot.zone_bk': '布魯克林',
            'loot.zone_cp': '中央公園',
            'loot.zone_legendary': '傳奇與控制點',
            'loot.filter_priority': '只看優先',
            'loot.legendary_mission': '傳奇',
            'loot.legendary_cp': '傳奇控制點',
            'loot.empty_priority': '目前篩選條件下無優先目標',
            'index.delta_range': '紀錄區間：{from} → {to}（共 {count} 筆快照）',
            'index.rate_hsk_ph': '爆頭擊殺: {val} /h',
            'index.rate_daily_kills': '今日擊殺: {val}',
            'index.rate_crit_rate': '暴擊率: {val}%',
            'index.rate_loot_ph': '每小時拾取: {val} /h',
            'index.hs_status_redline': '紅線',
            'index.hs_status_suspicious': '可疑',
            'index.hs_status_high': '偏高',
            'index.hs_status_normal': '正常',
            'index.vr_title': '社群人工認證紀錄',
            'index.vr_title_clean': '[認證白名單]',
            'index.vr_history_label': '歷史名稱時間軸：',
            'index.vr_evidence_label': '外部佐證：',
            'index.vr_type_cheater': '確認作弊者',
            'index.vr_type_companion': '確認外掛同夥',
            'index.vr_type_watchlist': '社群觀察名單',
            'index.vr_type_clean': '人工確認清白',
            'index.vr_default_verifier': '管理員',
            'index.vr_signed_by': '審核人員：{verifier} · {date}核實',
            'index.vr_clean_note': '已通過人工覆核，下方保留原始數據供參考',
            'index.vr_updated_at': '更新: {time}',
            'index.vr_no_summary': '（無公開備註）',
            'index.vr_old_name_notice': '※ 你查的「{old}」為曾用名，已自動對應到目前ID「{current}」',
            'index.vr_current_tag': ' (現用)',
            'index.vr_evidence_item': '佐證 #{n}',
            'index.toast_json_copied': '已複製完整JSON',
            'index.platform_no_stats': '已找到此Ubisoft帳號，但該ID尚無任何《全境封鎖2》遊玩紀錄，請重新確認暱稱或平台是否輸入錯誤',
            'index.platform_linked': '偵測到同帳號關聯平台：',
            'index.platform_switch': '改查 {plat} ({user})',
            'index.modal_titles_heading': '特工流派稱號與觸發條件總覽（共18項）',
            'index.modal_titles_sub': '所有特工流派稱號僅供風格與成就展示，不計入風險評分',
            'index.modal_tag_detail': '稱號觸發說明',
            'index.modal_view_all': '檢視全部18項稱號總覽',
            'index.modal_close': '關閉',

            // Tactical Guide Widget (v3.2 — dialogues strictly read from guide_config.json)
            'guide.title': 'SHD戰術導覽角',
            'guide.collapse': '收合戰術導覽角',
            'guide.expand': '展開戰術導覽角',

            // Batch Page
            'batch.title': '批次ID掃描與異常篩選 - SHD-Audit',
            'batch.heading': '批次特工名單掃描與指標比對',
            'batch.subheading': '逐格輸入特工ID，或直接貼上多行名單（自動依行拆分填入），掃描將依序查詢並套用4小時快取',
            'batch.prefix_hint_1': '※ 選填前綴強制指定平台：輸入 ',
            'batch.prefix_hint_2': '（不分大小寫）即可覆蓋預設平台',
            'batch.slots_prefix': '目前已開 ',
            'batch.slots_suffix': ' 格',
            'batch.slot_placeholder': '輸入Ubisoft特工ID',
            'batch.slot_remove_title': '移除此欄位',
            'batch.btn_start': '開始批次掃描',
            'batch.btn_scanning': '掃描中...',
            'batch.btn_add_row': '新增特工欄位',
            'batch.btn_clear': '清空欄位',
            'batch.btn_export_csv': '匯出CSV',
            'batch.btn_compare': '⚖️ 1v1並排對照 ({n}/2)',
            'batch.btn_retry_failed': '{n}筆失敗可重試',
            'batch.progress_init': '正在掃描特工名單...',
            'batch.progress_done_count': '{done} / {total} 完成',
            'batch.progress_scanning_item': '正在查詢 [{idx}/{total}]:',
            'batch.progress_scan_complete': '批次掃描完成（成功 {ok} 筆{retrySuffix}）',
            'batch.progress_scan_retry_suffix': '，{retry}筆失敗可重試',
            'batch.progress_retrying_item': '正在重試 [{idx}/{total}]:',
            'batch.progress_retry_count': '重試 {done} / {total}',
            'batch.progress_retry_complete': '重試完成：已補回 {recovered} / {total} 筆{stillSuffix}',
            'batch.progress_retry_still_suffix': '，仍有 {still} 筆可重試',
            'batch.filter_hsk': '只顯示爆頭擊殺 > 總擊殺計數異常',
            'batch.total_count_label': '總筆數:',
            'batch.th_compare': '對照',
            'batch.th_compare_title': '勾選2位特工進行1v1對照',
            'batch.th_player': '特工ID',
            'batch.th_playtime': '時數',
            'batch.th_npc_kills': 'NPC擊殺',
            'batch.th_pvp_kills': 'PvP擊殺',
            'batch.th_hsh': 'HS/h',
            'batch.th_killsh': 'Kills/h',
            'batch.th_hsk_pct': 'HSK / Total (%)',
            'batch.th_hs_hit': 'HS Hit %',
            'batch.th_dz_ratio': 'DZ XP / PVP',
            'batch.th_flags': '異常標籤',
            'batch.th_score': '風險分',
            'batch.empty': '尚無掃描數據，請在上方欄位輸入或貼上特工ID後點擊「開始批次掃描」',
            'batch.cmp_title': 'SHD-Audit｜1v1特工戰績並排對照',
            'batch.cmp_sub_suffix': ' · 專為Discord社群討論截圖優化',
            'batch.cmp_risk': '綜合風險分',
            'batch.cmp_no_vr': '無社群認證紀錄',

            // Report Page
            'report.title': '舉報作弊者 - SHD-Audit',
            'report.heading': '舉報外掛與違規',
            'report.subheading': '提供實戰外掛、坐掛車或異常刷等的截圖／影片連結，經管理員核實後才會公開紀錄',
            'report.guide_title': '佐證連結上傳指南（請貼外部公開連結）',
            'report.guide_img_label': '截圖證據',
            'report.guide_img_p1': '：請先上傳至免費圖床（如 ',
            'report.guide_img_p2': '）後貼上圖片連結',
            'report.guide_img_warn': '※ 請勿貼Discord圖片連結（cdn.discordapp.com），該連結數小時後會過期失效！',
            'report.guide_vid_label': '影片證據',
            'report.guide_vid_p1': '：請上傳至 ',
            'report.guide_vid_yt': 'YouTube（設為「不公開Unlisted」）',
            'report.guide_vid_or': ' 或 ',
            'report.guide_vid_p2': '後貼上影片網址',
            'report.guide_spam_label': '防灌水保護',
            'report.guide_spam_p1': '：同一IP每小時最多可送出',
            'report.guide_spam_limit': '3筆',
            'report.guide_spam_p2': '舉報，送出後將由管理員人工審核',
            'report.success_title': '已送出舉報，將由管理員人工核實',
            'report.lbl_username': '被舉報特工ID *',
            'report.ph_username': '輸入Ubisoft特工ID',
            'report.lbl_platform': '遊玩平台 *',
            'report.lbl_category': '舉報類型 *',
            'report.cat_cheat': '實戰外掛（自瞄／改射速／透視）',
            'report.cat_companion': '確認坐掛車／外掛同夥',
            'report.cat_xp': '異常刷經驗／代刷',
            'report.cat_other': '其他違規',
            'report.cat_whitelist_appeal': '誤判申訴／申請白名單',
            'report.appeal_heading': '認證白名單申請／人工覆核',
            'report.appeal_subheading': '若因特定流派（如電工、高難度速刷）導致數據偏高或異常，歡迎提交實戰錄影申請人工覆核',
            'report.appeal_lbl_username': '特工ID *',
            'report.appeal_lbl_category': '提交類型 *',
            'report.appeal_lbl_evidence': '實戰影片／佐證連結（選填）',
            'report.appeal_lbl_claimed_select': '選擇已綁定的本人特工檔案 *',
            'report.appeal_gate_login_title': '白名單申訴需先登入 Discord 並綁定本人特工帳號',
            'report.appeal_gate_login_desc': '為防止惡意灌水與冒名申請，僅接受已登入 Discord 並完成 Ubisoft 好友驗證綁定的本人特工檔案提出白名單申訴。',
            'report.appeal_gate_btn_login': '使用 Discord 登入並返回申訴',
            'report.appeal_gate_bind_title': '尚未綁定本人 Ubisoft 特工檔案',
            'report.appeal_gate_bind_desc': '您已登入 Discord，請先前往完成本人 Ubisoft 帳號認領綁定後，即可送出白名單申訴。',
            'report.appeal_gate_btn_bind': '前往綁定本人 Ubisoft 特工檔案',
            'report.appeal_lbl_desc': '申訴說明（請簡述遊玩流派、常打副本或數據偏高原因）*',
            'report.appeal_ph_desc': '請簡述您常玩的流派配裝、副本或數據偏高原因（限500字內）',
            'report.appeal_lbl_note': '申請人暱稱或聯絡備註（選填）',
            'report.appeal_btn_submit': '送出白名單申請',
            'report.appeal_success_title': '已送出白名單申請，經站長／高階管理員核實後即會加入認證白名單',
            'report.appeal_toast_ok': '白名單申請已送出',
            'report.lbl_evidence': '外部佐證連結（截圖／影片網址，支援多筆）*',
            'report.btn_add_url': '新增一筆連結',
            'report.ph_url': 'https://imgur.com/... 或 https://youtu.be/...',
            'report.lbl_desc': '情況說明（時間點、副本／暗區地點、異常行為描述）*',
            'report.ph_desc': '請簡述發生地點、時間點與具體外掛行為（限500字內）',
            'report.lbl_note': '舉報人暱稱或聯絡備註（選填）',
            'report.ph_note': '選填，例如Discord ID或匿名留空',
            'report.btn_submit': '送出舉報',
            'report.btn_submitting': '送出中...',
            'report.toast_max_urls': '單筆最多僅能附上10個佐證連結',
            'report.toast_need_url': '請至少填寫一個有效的外部佐證網址',
            'report.confirm_discord_cdn': '偵測到您附上了Discord圖片連結，Discord圖片連結約24小時後會自動失效，建議改上傳至Imgur / ImgBB，確定仍要送出嗎？',
            'report.toast_submit_ok': '舉報已送出',
            'batch.toast_compare_max': '1v1並排對照最多只能勾選2位特工',
            'batch.toast_compare_need2': '請先勾選剛好2位掃描成功的特工',
            'batch.toast_max_slots': '單次最多支援 {max} 個特工欄位',
            'batch.toast_paste_truncated': '已自動填入前 {count} 筆特工ID（上限 {max} 筆，其餘略過）',
            'batch.toast_paste_ok': '已自動拆分填入 {count} 筆特工ID',
            'batch.toast_empty': '請先輸入至少一個特工ID',
            'batch.toast_over_max': '單次最多查詢 {max} 個ID（目前 {count} 筆）',
            'batch.toast_scan_done': '掃描完成：成功 {ok} / {total} 筆',
            'batch.toast_retry_done': '重試完成：成功補回 {count} 筆',
            'batch.toast_csv_empty': '目前尚無可匯出的數據',
            'batch.toast_csv_done': 'CSV檔案已成功下載！',
            'batch.detected_count': '已辨識 {n} 位不重複特工',

            // Weights Page (SHD-Audit v2.1.2)
            'weights.title': 'SHD-Audit v2.1計分規則與門檻 - SHD-Audit',
            'weights.heading': 'SHD-Audit v2.1計分規則與門檻',
            'weights.subheading': '風險總分最高100分（爆頭45分／經驗效率20分／刷怪與撿寶30分／暗區PvP 10分），再跑過6步驟算出最終分級',
            'weights.btn_reload': '從檔案重載',
            'weights.btn_save': '儲存並套用',
            'weights.badge_readonly': '公開檢視（唯讀）',
            'weights.overview_title': '分級一覽（SHD-Audit v2.1）',
            'weights.appeal_btn': '申請白名單／人工審查',
            'weights.card_clean_title': '正常',
            'weights.card_clean_sub': '(Clean)',
            'weights.card_clean_desc': '各項數據都在正常範圍內',
            'weights.card_watch_title': '數據偏高',
            'weights.card_watch_sub': '(Watchlist)',
            'weights.card_watch_desc': '單項數據偏高，高手或農夫常見',
            'weights.card_susp_title': '數據異常',
            'weights.card_susp_sub': '(Suspicious)',
            'weights.card_susp_desc': '單項破表或多項數據異常，建議人工查看',
            'weights.card_high_title': '高風險',
            'weights.card_high_sub': '(High Risk)',
            'weights.card_high_desc': '踩到極端紅線，或同時有多項明顯異常',
            'weights.card_wl_title': '認證白名單',
            'weights.card_wl_badge': '歸零顯示',
            'weights.card_wl_sub': '(Verified Whitelist)',
            'weights.card_wl_desc': '看過實戰確認沒問題（後台仍留原分數，但不算進異常統計）',
            'weights.acc1_title': '1. 核心計分規則',
            'weights.acc1_c1_title': '每小時1,600爆頭硬紅線',
            'weights.acc1_c1_desc': '達1,600次以上直接列為高風險、至少85分，電工或氧化劑流派也不放行',
            'weights.acc1_c2_title': '每小時爆頭給分標準',
            'weights.acc1_c2_desc': '未滿600次0分、600–699次10分、700–999次20分、1,000–1,299次35分不重複加爆頭率、1,300次以上45分',
            'weights.acc1_c3_title': '電工／氧化劑防誤判機制',
            'weights.acc1_c3_desc': '爆頭率<1.5%且身體命中為爆頭100倍以上時，跳過1,300爆頭連帶高風險判定，但過1,600硬紅線仍照判',
            'weights.acc1_c4_title': '掛機刷怪起跳判定',
            'weights.acc1_c4_desc': '每小時殺1,000隻以上、撿寶率<5.0%且爆頭率<2.0%時，至少從50分「數據異常」起跳，不降級高風險',
            'weights.acc_ref_title': '2. 實戰數據參考',
            'weights.t1_ref_heading': '表一：178,543筆公開射擊樣本區間對照表',
            'weights.t1_ref_intro': '以下統計取自alexanderthegreat96/isac-ml公開的178,543筆玩家射擊樣本，用來說明為何1,000僅列為數據偏高、1,600才劃為高風險紅線',
            'weights.t1_col_hs': '每小時爆頭數區間',
            'weights.t1_col_rate': '樣本內標記異常比例（原始／加權）',
            'weights.t1_col_action': 'SHD-Audit v2.1對應處理',
            'weights.t1_r1_hs': '< 700',
            'weights.t1_r1_rate': '約0.4%（加權0.6%）',
            'weights.t1_r1_act': '0–20分（正常範圍為主）',
            'weights.t1_r2_hs': '700 – 999',
            'weights.t1_r2_rate': '約18.0%（加權39.1%）',
            'weights.t1_r2_act': '20分（純單項老手維持正常）',
            'weights.t1_r3_hs': '1,000 – 1,299',
            'weights.t1_r3_rate': '約44.5%（加權63.2%）',
            'weights.t1_r3_act': '35分（亮黃燈「數據偏高」，不直接判紅）',
            'weights.t1_r4_hs': '1,300 – 1,599',
            'weights.t1_r4_rate': '約51.4%（加權66.6%）',
            'weights.t1_r4_act': '45分（視其他異常指標連動判定）',
            'weights.t1_r5_hs': '>= 1,600',
            'weights.t1_r5_rate': '約58.6% – 80.3%（加權70.6% – 83.1%）',
            'weights.t1_r5_act': '85分（直接亮紅燈「高風險」）',
            'weights.t2_ref_heading': '表二：6種常見玩法與異常範例（已隱藏ID）',
            'weights.t2_col_type': '流派／型態（不含真實ID）',
            'weights.t2_col_feat': '關鍵數據特徵',
            'weights.t2_col_res': 'v2.1評分與分級',
            'weights.t2_col_why': '判定原因',
            'weights.t2_r1_type': '單刷傳奇硬核老手',
            'weights.t2_r1_feat': '3,000+小時 ／ 1,076爆頭/時 ／ 真實爆頭率16.6%',
            'weights.t2_r1_res': '35分｜數據偏高(Watchlist)',
            'weights.t2_r1_why': '僅每小時爆頭破千、其餘指標正常，給予安全緩衝不誤判紅燈',
            'weights.t2_r2_type': '氧化劑／電工技能流',
            'weights.t2_r2_feat': '1,170+小時 ／ 859爆頭/時 ／ 真實爆頭率0.41% ／ 身爆比241.8',
            'weights.t2_r2_res': '保護生效｜不列入高風險',
            'weights.t2_r2_why': '大量技能跳字拉高命中總數，系統自動辨識為電工流派並跳過複合紅線',
            'weights.t2_r3_type': '一槍流傳統狙擊手',
            'weights.t2_r3_feat': '真實爆頭率>=30% ／ 每小時爆頭<600 ／ 單殺爆頭<=1.5',
            'weights.t2_r3_res': '0–10分｜正常(Clean)',
            'weights.t2_r3_why': '槍法精準但每小時擊殺與爆頭總量仍在正常範圍，不會被誤傷',
            'weights.t2_r4_type': '掛機刷怪腳本型態',
            'weights.t2_r4_feat': '每小時擊殺>=1,000 ／ 掉寶拾取率<5.0% ／ 真實爆頭率<2.0%',
            'weights.t2_r4_res': '50分｜數據異常(Suspicious)',
            'weights.t2_r4_why': '極高擊殺卻幾乎不撿戰利品且極少爆頭，至少從50分起跳警示',
            'weights.t2_r5_type': '極端單項爆頭異常',
            'weights.t2_r5_feat': '2,800+小時 ／ 1,610+爆頭/時',
            'weights.t2_r5_res': '85分｜高風險(High Risk)',
            'weights.t2_r5_why': '超過每小時1,600爆頭硬紅線，直接判為高風險',
            'weights.t2_r6_type': '極端經驗值異常',
            'weights.t2_r6_feat': '開放世界每小時經驗值達千萬級',
            'weights.t2_r6_res': '85分｜高風險(High Risk)',
            'weights.t2_r6_why': '觸發極端經驗值異常條件，直接列為高風險',
            'weights.acc2_title': '3. 資料來源',
            'weights.acc2_ubi_desc': '即時特工戰績數據（遊玩時數、爆頭命中、武器命中、NPC擊殺、經驗值、拾取數、暗區與衝突戰統計）',
            'weights.acc2_proto_desc': '目標掉落與每週作戰任務資料來源（Data: ProtoTrack.gg）',
            'weights.acc2_isac_desc': '178,543筆公開射擊樣本，用來抓爆頭門檻；僅含射擊數據，不含經驗、掉寶與暗區數據',
            'weights.acc3_title': '4. 計分順序（共6步）',
            'weights.acc3_s1_title': '步驟1：認證白名單優先',
            'weights.acc3_s1_desc': '玩家在認證白名單內時，後台仍會保留原本算出的分數，對外顯示一律歸零為「正常(0.0分)」，也不算進異常統計',
            'weights.acc3_s2_title': '步驟2：未滿10小時不計分',
            'weights.acc3_s2_desc': '全帳號總遊玩時數未滿10小時，樣本數還太少，直接不計分並顯示「正常(0.0分)」',
            'weights.acc3_s3_title': '步驟3：四項直接判高風險條件',
            'weights.acc3_s3_desc': '符合任一項直接列為「高風險（至少85分）」：(1)每小時爆頭達1,600次以上；(2)每小時爆頭達1,000次以上，且爆頭率達30%以上或身爆比低於2.0；(3)每小時爆頭達1,300次以上且其餘三項合計達8分以上（觸發電工保護時跳過此條）；(4)長期極端經驗異常（遊玩PvE滿50小時、每小時經驗達1,200萬以上，且擊殺極低或單殺經驗異常過高）',
            'weights.acc3_s4_title': '步驟4：電工／氧化劑防誤判',
            'weights.acc3_s4_desc': '在步驟3複合判定前先檢查：爆頭率低於1.5%且身體命中為爆頭100倍以上時，自動跳過上面第(3)條複合判定，避免技能流派被誤傷',
            'weights.acc3_s5_title': '步驟5：掛機刷怪起跳判定',
            'weights.acc3_s5_desc': '每小時NPC擊殺達1,000隻以上、掉寶拾取率<5.0%且爆頭率低於2.0%時，總分至少從50分（數據異常）起跳；已判高風險者維持高風險',
            'weights.acc3_s6_title': '步驟6：新手期（10–30小時）封頂',
            'weights.acc3_s6_desc': '總遊玩時數在10至30小時之間時，一般項目加總最高壓在44.9分（數據偏高）；但若踩到步驟3或步驟5的條件，仍不受此封頂影響',
            'weights.acc4_title': '5. 完整設定檔（config/weights.yaml）',
            'weights.yaml_ro': 'YAML唯讀',
            'weights.yaml_rw': 'YAML熱重載',
            'weights.toast_reloaded': '已從檔案重新載入設定',
            'weights.toast_reload_err': '重載失敗: {msg}',
            'weights.toast_net_err': '網路連線失敗: {msg}',
            'weights.btn_applying': '套用中...',
            'weights.toast_saved': '設定已儲存並熱重載！',
            'weights.toast_save_err': '儲存失敗: {msg}',
            'weights.toast_save_exception': '儲存時發生錯誤: {msg}',
            'weights.unknown_error': '未知錯誤',
            'weights.syntax_error': '語法錯誤',
            'weights.cosmetic_heading': '專屬稱號特效與名字顏色預覽',
            'weights.cosmetic_notice': '純視覺特效展示，不影響風險評分；Discord社群成員可透過Discord登入並綁定特工檔案後，直接於戰績頁面自行設定套用',
            'weights.tab_weights': '計分標準',
            'weights.tab_titles': '18項流派稱號',
            'weights.tab_preview': '專屬特效預覽',
            'weights.cosmetic_preview_label': '即時預覽',
            'weights.cosmetic_name_input': '預覽特工名稱',
            'weights.cosmetic_title_input': '預覽稱號文字',
            'weights.cosmetic_name_section': '名字顏色與特效',
            'weights.cosmetic_badge_section': '專屬稱號徽章特效',
            'weights.cosmetic_mode_none': '預設純白',
            'weights.cosmetic_mode_solid': '純色',
            'weights.cosmetic_mode_gradient': '雙色漸層',
            'weights.cosmetic_mode_holographic': '三色全息',
            'weights.cosmetic_mode_preset': '經典預設',
            'weights.cosmetic_copy_btn': '一鍵複製配置',
            'weights.cosmetic_copied': '已複製配置！',
            'nav.discord_settings': '綁定與特效設定',
            'nav.discord_logout': '登出',
            'nav.admin_panel': '管理員後台',
            'nav.admin_entry': '管理員入口',
            'index.claim_edit_btn': '自訂稱號與特效',
            'index.claim_bind_btn': '綁定此檔案',
            'index.refresh_btn': '更新最新戰績',
            'batch.clear_btn': '清空欄位',
            'batch.no_vr_badge': '無社群認證紀錄',
            'batch.detected_count_one': '偵測到 1 筆',
            'loot.appearances_one': '出現 1 次',
            'loot.day_ago_short': '1 天前',
        },
        'en': {
            // Global / Navbar
            'site.subtitle': 'DIVISION 2 STATS AUDIT',
            'nav.single': 'Agent Lookup',
            'nav.batch': 'Batch Scan',
            'nav.report': 'Report / Appeal',
            'nav.auth': 'Local Auth',
            'nav.weights': 'Scoring Rules',
            'nav.admin_logged_in': 'Admin Panel',
            'nav.admin_entry': 'Admin Login',
            'nav.admin_short': 'Admin',
            'nav.detecting': 'Checking',
            'nav.online': 'Online',
            'nav.degraded': 'Degraded',
            'nav.offline': 'Offline',
            'nav.verifying': 'Verifying',
            'nav.unverified': 'Unverified',
            'nav.channels_title': 'Service Channels',
            'nav.channels_online_suffix': 'Online',
            'nav.channels_empty': 'No channel data',
            'nav.channel_n': 'Node {n}',
            'nav.channel_n_region': 'Node {n} · {region}',
            'nav.region_JP': 'JP',
            'nav.region_TW': 'TW',
            'nav.region_SG': 'SG',
            'nav.region_HK': 'HK',
            'nav.region_KR': 'KR',
            'nav.region_US': 'US',
            'nav.region_EU': 'EU',
            'nav.channel_online': 'Online',
            'nav.channel_offline': 'Offline',
            'nav.go_auth': 'Open Local Auth Setup →',
            'nav.discord_login': 'Discord Login',
            'nav.theme_light': 'Switch to Light Mode',
            'nav.theme_dark': 'Switch to Dark Mode',
            'nav.mobile_theme_light': 'Switch to Light Mode',
            'nav.mobile_theme_dark': 'Switch to Dark Mode',
            'nav.lang_switch_title': 'Switch Language (繁體中文 / English)',
            'anna.bar_status': 'A.N.N.A. // Connected to Rogue Agent Network',
            'anna.bar_exit': 'Return to [SHD Network]',
            'anna.overlay_warn': 'WARNING: ROGUE AGENT SIGNAL DETECTED',
            'anna.overlay_sub': 'A.N.N.A. is overriding ISAC terminal link...',
            'anna.overlay_skip': 'Click to skip',
            'banner.maintenance': 'All channels are offline. Only cached player records are currently available.',
            'banner.partial_offline': 'Some channels are offline, but the service remains operational.',
            'banner.all_offline': 'All channels are offline. Only cached player records are currently available.',
            'footer.disclaimer': 'Unofficial Project: SHD-Audit is an unofficial open-source project and is not affiliated with, endorsed by, or connected to Ubisoft Entertainment or Massive Entertainment. All game titles, trademarks, and raw statistics belong to their respective owners.',
            'footer.disclaimer_2': 'Data Attribution: Player stats and targeted loot are sourced from Ubisoft public stats and ProtoTrack.gg (https://prototrack.gg/).',
            'footer.docs': 'Scoring Rules',
            'footer.opensource': 'Open-source on GitHub:',
            'footer.contact': 'Developer Contact:',
            'footer.issues': 'Bug Reports / Feedback:',
            'about.diff_spec_label': 'Specialization Kills: ',
            'about.diff_spec_val': 'Ubisoft only provides kill counts for the 3 launch specializations (Demolitionist, Sharpshooter, Survivalist). Gunner, Technician, and Firewall only report switch counts.',
            'about.diff_wpn_label': 'Weapon Categories: ',
            'about.diff_wpn_val': 'Assault Rifles, LMGs, Rifles, and Marksman Rifles have no kill stats available. Only Shotguns, SMGs, Pistols, and Mounted Weapons are shown.',
            'about.diff_gs_label': 'Gear Score: ',
            'about.diff_gs_val': 'Retired by Ubisoft after Lv. 40 (always 0) and hidden from reports.',
            'about.diff_fac_label': 'Faction Names: ',
            'about.diff_fac_val': 'Some third-party platforms mismatch faction names. SHD-Audit follows the actual in-game factions (Black Tusk, True Sons, Outcasts, Hyenas).',
            'about.diff_pt_label': 'Total Playtime: ',
            'about.diff_pt_val': 'Counts total online time including the White House, safe houses, and lobby, so it runs slightly higher than PvE + DZ + Conflict combat time alone.',
            'changelog.tab': 'Changelog',
            'changelog.title': 'System Changelog',
            'claim.confirm_name': 'Confirm Name',
            'changelog.v220_1': 'Added recent activity snapshots and delta timeline monitoring with smart deduplication',
            'changelog.v220_2': 'Upgraded whitelist appeal flow with Discord login and Ubisoft profile binding gate',
            'changelog.v220_3': 'Added low-priority background poller and whitelist spotcheck scheduler (env-configurable)',
            'changelog.v220_4': 'Hardened public /health telemetry and fixed bilingual i18n copy & raw key fallbacks',
            'changelog.v200_1': 'Added Discord login and agent profile binding system',
            'changelog.v200_2': 'Added inline custom title & effect editor and self-service unbinding',
            'changelog.v200_3': 'Unlocked all name and title badge effects (up to 3 custom titles per user)',
            'changelog.v200_4': 'Expanded query pool to 12 channels with automatic Round-Robin verification',
            'changelog.v200_5': 'Risk scoring weights upgraded with extreme XP gain rate detection and override',
            'changelog.v200_6': 'Navbar and binding modal layout polish with minor bug fixes',
            'changelog.v100_1': 'UI enhancements and custom title system release',
            'changelog.v100_2': 'Added daily & weekly targeted loot information',
            'changelog.v100_3': 'Added English interface support',
            'changelog.v100_4': 'Expanded proxy pool to 9 channels',
            'changelog.close': 'Close',
            'admin_login.title': 'Admin Login',
            'admin_login.desc': 'Enter the Master Key or your assigned Admin Key to access the moderation panel (locked for 15 minutes after 5 consecutive failed attempts).',
            'admin_login.placeholder': 'Enter Admin Key',
            'admin_login.submit': 'Log In to Admin Panel',
            'admin_login.err_failed': 'Login failed',
            'admin_login.err_invalid': 'Invalid Admin Key. Please check and try again.',
            'admin_login.err_locked': 'Too many consecutive failed attempts. Locked for 15 minutes.',
            'admin_login.success': 'Logged in successfully!',
            'admin.title': 'Community Reports & Verified List Console',
            'admin.stat_pending': 'Pending:',
            'admin.stat_unit': '',
            'admin.stat_verified': 'Verified:',
            'admin.btn_check_names': 'Check Renames',
            'admin.btn_refresh': 'Refresh',
            'admin.btn_logout': 'Log Out',
            'admin.tab_reviews': '⚖️ Reports & Records',
            'admin.tab_titles': '🏅 Custom Titles',
            'admin.tab_logs': '📋 Team Audit Logs',
            'admin.tab_keys': '🔑 Keys & Health',
            'admin.queue_title': 'Visitor Report Queue',
            'admin.manual_title': 'Create / Edit Verified Record (Blacklist / Whitelist)',
            'admin.lbl_agent': 'Ubisoft Agent ID *',
            'admin.ph_agent': 'Enter Agent Name',
            'admin.lbl_plat': 'Platform',
            'admin.lbl_type': 'Classification *',
            'admin.opt_cheater': 'Confirmed Cheater (confirmed_cheater)',
            'admin.opt_companion': 'Cheater Companion (cheater_companion)',
            'admin.opt_watchlist': 'Watchlist (watchlist)',
            'admin.opt_clean': 'Verified Clean (verified_clean)',
            'admin.lbl_sig': 'Reviewer Signature (Auto-filled, Read-only)',
            'admin.lbl_date': 'Verified Date *',
            'admin.lbl_pid': 'Profile ID (Optional, auto-resolved if blank)',
            'admin.ph_pid': 'UUID (optional if online)',
            'admin.lbl_urls': 'Public Evidence URLs (one http/https URL per line)',
            'admin.lbl_summary': 'Public Reviewer Note (shown on player card)',
            'admin.ph_summary': 'e.g., Video proof of aimbot/wallhack, or cleared after manual review',
            'admin.btn_save_record': 'Save Record',
            'admin.verified_title': 'Verified List & Nickname History',
            'admin.logs_title': 'Team Audit Logs (Immutable)',
            'admin.logs_desc': 'Append-only log of all approvals, rejections, records, revocations, triage notes, keys, and weight changes.',
            'admin.btn_reload': 'Reload',
            'admin.ph_actor': 'Filter by actor signature (e.g., TiM)',
            'admin.opt_all_actions': 'All Action Types',
            'admin.btn_filter': 'Apply Filter',
            'admin.ct_title': 'Grant Permanent Custom Title',
            'admin.ct_desc': 'Permanently bound to Ubisoft profile ID. Custom titles and name styles take priority on stats pages and PNG cards.',
            'admin.ct_target': 'Agent ID or Ubisoft UUID *',
            'admin.ct_ph_target': 'Enter Agent ID (or paste UUID)',
            'admin.ct_text': 'Title Text *',
            'admin.ct_ph_text': 'e.g., 🛠️ Pioneer Tester',
            'admin.ct_style': 'Badge Style',
            'admin.ct_note': 'Grant Description (shown on click/hover)',
            'admin.ct_ph_note': 'e.g., Thanks for testing and feedback',
            'admin.ct_submit': 'Grant Title',
            'admin.ct_list_title': 'Granted Custom Titles',
            'admin.mon_title': 'Owner Monitor: System & Cache Health',
            'admin.mon_weekly_test': 'Send Test Weekly Report',
            'admin.mon_refresh': 'Refresh Status',
            'admin.mon_status': 'System Status',
            'admin.mon_cached': 'Cached Agents',
            'admin.mon_mem': 'Memory (RSS)',
            'admin.mon_cred': 'Credential TTL',
            'admin.keys_title': 'Owner Console: Issue / Revoke Admin Keys',
            'admin.keys_test_alert': 'Send Test Alert',
            'admin.keys_ph_label': 'Internal Label (e.g., TiM Trial Key)',
            'admin.keys_ph_sig': 'Signature (blank = label, e.g., TiM)',
            'admin.keys_submit': 'Generate Key',
            'admin.keys_reveal_warn': '⚠️ Shown only once. Copy and share this key immediately:',
            'admin.keys_copy': 'Copy Key',
            'admin.empty_reports': 'No pending visitor reports.',
            'admin.empty_verified': 'No verified records yet.',
            'admin.empty_logs': 'No matching audit logs found.',
            'admin.err_load': 'Load failed: ',
            'admin.copied_key': 'Admin key copied to clipboard!',
            'admin.confirm_revoke_key': 'Revoke and disable this Admin Key immediately? Access will be revoked at once.',
            'admin.confirm_revoke_rec': 'Revoke and remove this verified record?',
            'admin.confirm_revoke_title': 'Remove permanent custom title "{t}"?',

            // Index Page
            'index.title': 'SHD-Audit | The Division 2 Agent Stats Audit',
            'index.heading': 'Agent Stats Lookup & Anomaly Audit',
            'index.subheading': 'Direct Ubisoft Connect stats with transparent 4-track scoring and anti-false-positive filters.',
            'index.input_placeholder': 'Enter Ubisoft Agent ID (PC / PSN / Xbox)',
            'index.plat_auto': 'Auto Detect',
            'index.plat_uplay': 'PC (Ubisoft)',
            'index.plat_psn': 'PlayStation (PSN)',
            'index.plat_xbl': 'Xbox (XBL)',
            'index.btn_submit': 'Lookup',
            'index.recent_label': 'Recent:',
            'index.clear_recent': 'Clear',
            'index.cleared_recent': 'Cleared local search history',
            'index.cloud_hint': 'Public no-login lookup active — synced with Ubisoft stats, refreshed every 4 hours (manual refresh available).',
            'index.loading_ring_shd': 'SHD CORE // ISAC TACTICAL SCAN',
            'index.loading_ring_anna': 'ANNA CORE // ROGUE NETWORK ANALYSIS',
            'index.loading_bar_shd': 'ISAC // SHD TACTICAL AUDIT PIPELINE',
            'index.loading_bar_anna': 'ANNA // ROGUE NETWORK ANALYSIS',
            'index.loading_target': 'Target Agent:',
            'index.loading_stage_1': 'Resolving Agent ID...',
            'index.loading_stage_2': 'Fetching official Ubisoft stats...',
            'index.loading_stage_3': 'Running 4-track checks & false-positive filters...',
            'index.loading_stage_4': 'Checking community records & building report...',
            'index.loading_stage_done': 'Audit Complete',
            'index.err_title': 'Lookup Failed',
            'index.btn_refresh': 'Refresh Stats',
            'index.btn_refreshing': 'Refreshing...',
            'index.btn_report': 'Report Agent',
            'index.btn_copy_md': 'Copy Discord Report',
            'index.btn_export_png': 'Export PNG Card',
            'index.btn_exporting_png': 'Exporting...',
            'index.btn_titles_catalog': '18 Agent Titles',
            'index.prev_names': 'Former IDs:',
            'index.status_label': 'Data Time:',
            'index.status_live': 'Live Update',
            'index.status_cached': 'Recent Snapshot',
            'index.status_stale': 'Cached Fallback',
            'index.risk_total': 'Overall Risk Score',
            'index.tracks_heading': '4-Track Audit Breakdown',
            'index.tracks_link': 'View Thresholds ➔',
            'index.tab_pr': 'Population Percentile (PR)',
            'index.tab_delta': 'Recent Activity Delta',
            'index.pr_sample': 'vs. {n} Clean Agents',
            'index.pr_note': '※ Compared only against Clean agents on the same platform (≥ 30h playtime). White line = Median, Gold line = Top 5%. Reference only; does not affect risk score.',
            'index.pr_higher_than': 'Ahead of {pr}% of agents',
            'index.pr_median_ratio': '{ratio}x Median',
            'index.pr_median': 'Median: {val}',
            'index.pr_top5': 'Top 5%: {val}',
            'index.delta_empty': 'No recent activity interval recorded yet.',
            'index.delta_title': 'Recent Activity Delta',
            'index.delta_hours': 'Playtime Added',
            'index.delta_hs': 'Recent Headshots/h',
            'index.delta_hs_sub': 'Window cumulative avg',
            'index.delta_help_btn': 'How it works',
            'index.delta_help_title': 'How Is Recent Activity Calculated?',
            'index.delta_help_aria': 'How is Recent Activity calculated?',
            'index.delta_help_close_aria': 'Close dialog',
            'index.delta_help_b1_label': 'Time Window: ',
            'index.delta_help_b1_text': 'Cumulative average since this account was first looked up here — not a single-session spike or lifetime average.',
            'index.delta_help_b2_label': 'Variance Factors: ',
            'index.delta_help_b2_text': 'Headshot-heavy builds (Heartbreaker, shotgun, marksman), event farms, or a few high sessions can pull the average up.',
            'index.delta_help_b3_label': 'Slice Visibility: ',
            'index.delta_help_b3_text': 'Detailed records are available to the account owner and admins only',
            'index.delta_kills': 'Recent NPC Kills/h',
            'index.details_toggle': 'Expand Full Combat Stats & Raw API Data (Account · Combat · Analysis · JSON)',
            'index.details_account': 'Account Info',
            'index.details_combat': 'Combat Record',
            'index.details_analysis': 'Combat Analysis',
            'index.details_json': 'Raw API JSON',
            'index.copy_json': 'Copy JSON',
            'index.collapse_tags': 'Collapse',
            'index.expand_tags_title': 'Show all {n} titles',
            'index.collapse_tags_title': 'Collapse extra titles',
            'index.key_metric': 'Key Metric',
            'index.risk_clean_label': 'CLEAN',
            'index.risk_clean_desc': 'All metrics within normal ranges; no anomaly thresholds triggered.',
            'index.risk_watch_label': 'WATCHLIST',
            'index.risk_watch_desc': 'Single metric elevated; common among top veterans or farmers.',
            'index.risk_susp_label': 'SUSPICIOUS',
            'index.risk_susp_desc': 'Significant deviation or multiple anomalies; manual review recommended.',
            'index.risk_high_label': 'HIGH RISK',
            'index.risk_high_desc': 'Extreme statistical thresholds or multiple anomaly patterns triggered.',
            'index.risk_whitelist_label': 'Verified Whitelist',
            'index.risk_whitelist_desc': 'Cleared via manual / gameplay review.',
            'index.toast_whitelist': '[ISAC] Verification Passed: Registered on SHD Whitelist',
            'index.toast_emp': '{prefix} WARNING: High-Anomaly Agent Signal Detected',
            'index.toast_refreshed': 'Fetched latest Ubisoft stats!',
            'index.toast_cooldown': 'Recently refreshed. Please retry in {sec}s.',
            'index.toast_stale': 'Cloud credentials under maintenance; showing cached fallback.',
            'index.toast_png_copied': 'PNG report image copied to clipboard (Ctrl+V directly into Discord) and PNG downloaded!',
            'index.toast_png_copied_only': 'PNG report image copied to clipboard (Ctrl+V directly into Discord)!',
            'index.toast_png_copy_unsupported': 'Your browser does not support clipboard image copy. Please use Download Image.',
            'index.toast_png_downloaded': 'PNG report image downloaded — ready to upload to Discord!',
            'index.png_modal_title': 'Report Image Preview',
            'index.png_mode_full': '📋 Full Report',
            'index.png_mode_card': '🪪 Agent Card',
            'index.png_mode_switching': 'Rendering...',
            'index.png_btn_copy': 'Copy Image',
            'index.png_btn_download': 'Download Image',
            'index.toast_md_copied': 'Discord Markdown report copied to clipboard!',
            'index.btn_refreshing': 'Refreshing...',
            'index.btn_generating_png': 'Generating...',
            'index.toast_cooldown_short': 'Recently refreshed. Please try again shortly.',
            'index.toast_refresh_failed': 'Refresh failed; showing previously loaded stats.',
            'index.toast_refresh_error': 'Refresh failed: {msg}',
            'index.toast_cb_reset': 'Circuit breaker reset',
            'index.toast_cb_failed': 'Circuit breaker reset failed: {msg}',
            'index.toast_json_copied': 'Full JSON copied to clipboard',
            'index.toast_copy_failed': 'Copy failed',
            'index.toast_no_report_png': 'Please audit an agent before exporting a report image',
            'index.toast_png_failed': 'Failed to generate report image: {msg}',
            'index.toast_copy_manual': 'Clipboard copy failed; please copy manually',
            'index.toast_recent_cleared': 'Local recent search history cleared',
            'index.btn_copy_link': 'Copy Link',
            'index.toast_link_copied': 'Result link copied to clipboard!',
            'index.delta_vs_days': 'vs. {days} days ago: {parts}',
            'index.delta_vs_day_one': 'vs. 1 day ago: {parts}',
            'index.delta_vs_prev': 'vs. last record: {parts}',
            'index.delta_kills_unit': '+{val} kills',
            'index.tip_playtime': 'Fetched directly from Ubisoft\'s in-game API, counting active playtime only (excluding main menu, character select, or console idle time). This is why it is usually lower than total app runtime shown on PS5, Xbox, or Ubisoft Connect.',
            'index.tip_hs': 'Calculated directly as (Total Headshots ÷ Total Weapon Hits) and (Total Headshots ÷ Active Playtime). Other third-party trackers may use different denominators (such as total kills or system runtime), causing differences. All formulas are transparent on the Scoring Rules page.',
            'index.tip_crit': 'Reflects lifetime combat statistics from the API rather than your current gear sheet CHC. It is naturally affected by missed shots, skill builds, and earlier leveling gear.',
            'index.tip_hsk': 'Calculated as (Total Headshot Kills ÷ Total NPC Kills). Platforms that mix headshot hits or mismatched API fields may show inflated ratios.',
            'index.tip_body_hits': 'Total Body Hits: {bodyHits} (Weapon Hits − Headshot Hits)\nBody Hits / hr: {bodyHitsPerHour} /h (Total Body Hits ÷ Total Playtime)\n\nThe Ubisoft API does not expose a separate body-hits field, so this is derived by subtracting headshot hits from total weapon hits. Unusually high values often come from Oxidizer / skill tick damage and are not used alone as a cheat indicator.',
            'index.tip_xp': '[Scope & Conversion]\n• 1 SHD Level = 700,000 XP.\n• Open World XP counts open-world activities only. The Summit and standalone missions/modes are generally excluded from Open World XP (unless the player is in a clan, where they appear in Clan XP; Clan XP is cumulative during clan membership and is never added directly to Open World XP). Thus actual Watch Level may exceed the converted estimate without causing false positives.\n\n[Official Event Caps]\n• Every official 3× / 5× SHD XP event has a hard per-account cap of 1,000 SHD levels (700M XP); bonus stops once reached.\n• Expertise 3× and Season Pass 2×/5× events do NOT count toward Open World / SHD XP.\n\n[2026 Official SHD XP Events (Updated Ongoing)]\n• Early Mar 2026 (week of Mar 4): 5× SHD XP (10th Anniversary, cap 1,000 SHD / 700M XP)\n• Late Apr 2026 (week of Apr 23): 3× SHD XP (cap 1,000 SHD / 700M XP)\n• Mid Jul 2026 (week of Jul 14): 3× SHD XP (cap 1,000 SHD / 700M XP)\n※ Exclusions: Aug 11–27, 2026 was Season Pass XP; late Nov 2026 was Expertise 3× XP (neither counts toward SHD XP). As of Dec 11, 2026, Y8S4 has not yet launched an SHD XP event.',
            'index.t2_no_clan_note': 'No clan XP recorded; The Summit and some standalone modes cannot be observed via external API',
            'index.t2_farmer_note': 'Legendary Control Points, multi-directive squads, or XP events can push this up. If the other three tracks are 0, it is normal open-world farming variance.',
            'loot.title': 'Daily Escalation Targeted Loot',
            'loot.weekly_missions': 'Weekly Missions & Daily Loot',
            'loot.caches': 'Prototype Caches',
            'loot.gear_cache': 'Gear Cache',
            'loot.weapon_cache': 'Weapon Cache',
            'loot.schematic_caches': 'Schematic Caches',
            'loot.talent_schematics': 'Talent Schematics',
            'loot.attribute_schematics': 'Attribute Schematics',
            'loot.appearances': '{n} times',
            'loot.appearances_one': '{n} time',
            'loot.days_ago_short': '{n} days ago',
            'loot.day_ago_short': '{n} day ago',
            'loot.today_short': 'today',
            'loot.days_ago': 'Last seen {n}d ago',
            'loot.today': 'Last seen today',
            'loot.source': 'Data: ',
            'loot.updated': 'Updated: ',
            'loot.reset_countdown': 'Next reset in {hhmmss} (Daily 16:00 UTC+8)',
            'loot.share_png': 'Share PNG',
            'loot.copy_text': 'Copy Text',
            'loot.generating_png': 'Rendering…',
            'loot.toast_text_copied': 'Targeted loot text report copied',
            'loot.toast_copy_failed': 'Copy failed. Please copy manually.',
            'loot.toast_png_failed': 'Failed to generate image: {msg}',
            'loot.png_modal_title': 'Targeted Loot Preview',
            'loot.meta_badge': '★ META',
            'loot.priority_badge': 'Priority',
            'loot.priority_tip': 'Marked as "Priority Loot" on ProtoTrack.gg (featured or high-value farming target).',
            'loot.mode_escalation': 'Escalation',
            'loot.mode_standard': 'Standard',
            'loot.title_standard': 'Daily Targeted Loot',
            'loot.zone_dc': 'Washington, D.C.',
            'loot.zone_ny': 'New York',
            'loot.zone_bk': 'Brooklyn',
            'loot.zone_cp': 'Central Park',
            'loot.zone_legendary': 'Legendaries & CPs',
            'loot.filter_priority': 'Priority only',
            'loot.legendary_mission': 'Legendary',
            'loot.legendary_cp': 'Legendary CP',
            'loot.empty_priority': 'No priority targets in this view',
            'index.delta_range': 'Window: {from} → {to} ({count} snapshots)',
            'index.rate_hsk_ph': 'HS Kills: {val} /h',
            'index.rate_daily_kills': 'Daily Kills: {val}',
            'index.rate_crit_rate': 'Crit Rate: {val}%',
            'index.rate_loot_ph': 'Loot / hr: {val} /h',
            'index.hs_status_redline': 'Redline',
            'index.hs_status_suspicious': 'Suspicious',
            'index.hs_status_high': 'Elevated',
            'index.hs_status_normal': 'Normal',
            'index.vr_title': 'Community Verified Record',
            'index.vr_title_clean': '[Verified Whitelist]',
            'index.vr_history_label': 'Username History:',
            'index.vr_evidence_label': 'External Evidence:',
            'index.vr_type_cheater': 'Confirmed Cheater',
            'index.vr_type_companion': 'Confirmed Cheater Companion',
            'index.vr_type_watchlist': 'Community Watchlist',
            'index.vr_type_clean': 'Verified Clean',
            'index.vr_default_verifier': 'Admin',
            'index.vr_signed_by': 'Verified by {verifier} · {date}',
            'index.vr_clean_note': 'Manually verified clean. Raw stats are kept below for reference.',
            'index.vr_updated_at': 'Updated: {time}',
            'index.vr_no_summary': '(No public notes)',
            'index.vr_old_name_notice': 'Former ID "{old}" matched to current ID "{current}" via name history.',
            'index.vr_current_tag': ' (Current)',
            'index.vr_evidence_item': 'Evidence #{n}',
            'index.toast_json_copied': 'Full JSON copied to clipboard',
            'index.platform_no_stats': 'Ubisoft account found, but this ID has no The Division 2 play history. Please double-check the username or platform.',
            'index.platform_linked': 'Linked platform accounts detected:',
            'index.platform_switch': 'Check {plat} ({user})',
            'index.modal_titles_heading': '18 Agent Playstyle Titles & Unlock Criteria',
            'index.modal_titles_sub': 'All playstyle titles are for profile showcase only and do not count toward cheat risk scores.',
            'index.modal_tag_detail': 'Title Trigger Details',
            'index.modal_view_all': 'View All 18 Titles',
            'index.modal_close': 'Close',

            // Tactical Guide Widget (v3.2 — dialogues strictly read from guide_config.json)
            'guide.title': 'SHD Tactical Guide',
            'guide.collapse': 'Collapse Tactical Guide',
            'guide.expand': 'Expand Tactical Guide',

            // Batch Page
            'batch.title': 'Batch Scan & 1v1 Compare | SHD-Audit',
            'batch.heading': 'Batch Agent Scanner & 1v1 Side-by-Side Compare',
            'batch.subheading': 'Enter Agent IDs individually or paste multiple lines at once (auto-split). Respects API throttling and 4h cache.',
            'batch.prefix_hint_1': '※ Optional platform prefix: enter ',
            'batch.prefix_hint_2': ' (case-insensitive) to override the selected platform.',
            'batch.slots_prefix': 'Slots: ',
            'batch.slots_suffix': ' open',
            'batch.slot_placeholder': 'Enter Ubisoft Agent ID',
            'batch.slot_remove_title': 'Remove slot',
            'batch.btn_start': 'Start Batch Scan',
            'batch.btn_scanning': 'Scanning...',
            'batch.btn_add_row': 'Add Slot',
            'batch.btn_clear': 'Clear Slots',
            'batch.btn_export_csv': 'Export CSV',
            'batch.btn_compare': '⚖️ 1v1 Compare ({n}/2)',
            'batch.btn_retry_failed': 'Retry Failed ({n})',
            'batch.progress_init': 'Scanning agent roster...',
            'batch.progress_done_count': '{done} / {total} Done',
            'batch.progress_scanning_item': 'Scanning [{idx}/{total}]:',
            'batch.progress_scan_complete': 'Batch scan complete ({ok} succeeded{retrySuffix})',
            'batch.progress_scan_retry_suffix': ', {retry} retryable',
            'batch.progress_retrying_item': 'Retrying [{idx}/{total}]:',
            'batch.progress_retry_count': 'Retry {done} / {total}',
            'batch.progress_retry_complete': 'Retry complete: recovered {recovered} / {total}{stillSuffix}',
            'batch.progress_retry_still_suffix': ' ({still} still retryable)',
            'batch.filter_hsk': 'Show Headshot Kills > Total Kills only (Counter Anomaly)',
            'batch.total_count_label': 'Total:',
            'batch.th_compare': 'Pick',
            'batch.th_compare_title': 'Select 2 agents for 1v1 comparison',
            'batch.th_player': 'Player',
            'batch.th_playtime': 'Playtime',
            'batch.th_npc_kills': 'NPC Kills',
            'batch.th_pvp_kills': 'PVP Kills',
            'batch.th_hsh': 'HS/h',
            'batch.th_killsh': 'Kills/h',
            'batch.th_hsk_pct': 'HSK / Total (%)',
            'batch.th_hs_hit': 'HS Hit %',
            'batch.th_dz_ratio': 'DZ XP / PVP',
            'batch.th_flags': 'Flags',
            'batch.th_score': 'Risk Score',
            'batch.empty': 'No scan results yet. Enter or paste Agent IDs above and click "Start Batch Scan".',
            'batch.cmp_title': 'SHD-Audit | 1v1 Side-by-Side Comparison',
            'batch.cmp_sub_suffix': ' · Optimized for Discord community screenshots',
            'batch.cmp_risk': 'Overall Risk Score',
            'batch.cmp_no_vr': 'No Community Verification Record',

            // Report Page
            'report.title': 'Report Cheater - SHD-Audit',
            'report.heading': 'Report Cheater / Violation',
            'report.subheading': 'Submit external evidence links for active cheats, cheater companions, or XP exploits. All reports require manual admin review before publishing.',
            'report.guide_title': 'Evidence Link Guide (Public External URLs Only)',
            'report.guide_img_label': 'Screenshots',
            'report.guide_img_p1': ': Upload to a free image host (e.g., ',
            'report.guide_img_p2': ') and paste the direct link.',
            'report.guide_img_warn': '※ Do NOT paste Discord CDN links (cdn.discordapp.com) — they expire within hours!',
            'report.guide_vid_label': 'Videos',
            'report.guide_vid_p1': ': Upload to ',
            'report.guide_vid_yt': 'YouTube (Unlisted)',
            'report.guide_vid_or': ' or ',
            'report.guide_vid_p2': ' and paste the video URL.',
            'report.guide_spam_label': 'Anti-Spam Protection',
            'report.guide_spam_p1': ': Max ',
            'report.guide_spam_limit': '3 reports/hour',
            'report.guide_spam_p2': ' per IP. Submissions enter the admin review queue.',
            'report.success_title': 'Report submitted to the review queue; published only after admin verification.',
            'report.lbl_username': 'Reported Agent ID *',
            'report.ph_username': 'Enter Ubisoft Agent ID',
            'report.lbl_platform': 'Platform *',
            'report.lbl_category': 'Violation Category *',
            'report.cat_cheat': 'Active Cheating (Aimbot / RPM / Wallhack)',
            'report.cat_companion': 'Confirmed Cheater Companion / Carry',
            'report.cat_xp': 'Abnormal XP Exploit / Boosting',
            'report.cat_other': 'Other Violation',
            'report.cat_whitelist_appeal': 'False-Positive Appeal / Whitelist',
            'report.appeal_heading': 'Whitelist Appeal / Manual Review',
            'report.appeal_subheading': 'If your metrics are elevated due to specific builds (e.g., Skill/Oxidizer) or high-efficiency farming, submit gameplay videos for manual verification.',
            'report.appeal_lbl_username': 'Agent ID *',
            'report.appeal_lbl_category': 'Submission Type *',
            'report.appeal_lbl_evidence': 'Gameplay Video / Verification URLs (Optional)',
            'report.appeal_lbl_claimed_select': 'Select Your Bound Agent Profile *',
            'report.appeal_gate_login_title': 'Discord Login & Ubisoft Profile Binding Required',
            'report.appeal_gate_login_desc': 'To prevent spam and impersonation, whitelist appeals are only accepted for Ubisoft profiles bound to your Discord account.',
            'report.appeal_gate_btn_login': 'Login with Discord & Return to Appeal',
            'report.appeal_gate_bind_title': 'No Bound Ubisoft Profile Found',
            'report.appeal_gate_bind_desc': 'You are logged into Discord. Please bind your Ubisoft profile first before submitting a whitelist appeal.',
            'report.appeal_gate_btn_bind': 'Bind My Ubisoft Profile',
            'report.appeal_lbl_desc': 'Appeal Explanation (Build, regular missions, or reason for elevated metrics) *',
            'report.appeal_ph_desc': 'Briefly explain your build, missions farmed, or reason for elevated stats (max 500 chars)',
            'report.appeal_lbl_note': 'Applicant Nickname or Contact Note (Optional)',
            'report.appeal_btn_submit': 'Submit Appeal to Review Queue',
            'report.appeal_success_title': 'Whitelist appeal submitted to the manual review queue; once verified by an Admin/Owner, it will be added to the Verified Whitelist.',
            'report.appeal_toast_ok': 'Whitelist appeal submitted to the manual review queue!',
            'report.lbl_evidence': 'External Evidence URLs (Screenshots / Videos, multiple supported) *',
            'report.btn_add_url': 'Add URL',
            'report.ph_url': 'https://imgur.com/... or https://youtu.be/...',
            'report.lbl_desc': 'Incident Details (Timestamp, Mission / DZ Location, Behavior) *',
            'report.ph_desc': 'Describe location, video timestamps, and specific cheating behavior (max 500 chars)',
            'report.lbl_note': 'Reporter Nickname or Contact Note (Optional)',
            'report.ph_note': 'Optional, e.g. Discord ID or leave blank for anonymous',
            'report.btn_submit': 'Submit Report to Review Queue',
            'report.btn_submitting': 'Submitting...',
            'report.toast_max_urls': 'Maximum 10 evidence URLs per report',
            'report.toast_need_url': 'Please enter at least one valid external evidence URL',
            'report.confirm_discord_cdn': 'Discord CDN image links expire after ~24 hours. We recommend uploading to Imgur / ImgBB instead. Submit anyway?',
            'report.toast_submit_ok': 'Report submitted to the admin review queue!',
            'batch.toast_compare_max': '1v1 Compare supports at most 2 selected agents',
            'batch.toast_compare_need2': 'Please select exactly 2 succeeded agents first',
            'batch.toast_max_slots': 'Maximum {max} agent slots per scan',
            'batch.toast_paste_truncated': 'Filled first {count} Agent IDs (limit {max}; remaining skipped)',
            'batch.toast_paste_ok': 'Auto-filled {count} Agent IDs',
            'batch.toast_empty': 'Please enter at least one Agent ID',
            'batch.toast_over_max': 'Max {max} IDs per scan (entered {count})',
            'batch.toast_scan_done': 'Scan complete: {ok} / {total} succeeded',
            'batch.toast_retry_done': 'Retry complete: recovered {count}',
            'batch.toast_csv_empty': 'No data available to export yet',
            'batch.toast_csv_done': 'CSV file downloaded!',
            'batch.detected_count': 'Detected {n} unique agents',
            'batch.detected_count_one': 'Detected 1 unique agent',

            // Weights Page (SHD-Audit v2.1.2)
            'weights.title': 'SHD-Audit v2.1 Scoring Rules - SHD-Audit',
            'weights.heading': 'SHD-Audit v2.1 Scoring Rules',
            'weights.subheading': 'Risk score caps at 100 (Headshots 45 / XP Rate 20 / Kills & Loot 30 / DZ PvP 10), then runs through 6 steps to get the final tier.',
            'weights.btn_reload': 'Reload File',
            'weights.btn_save': 'Save & Apply',
            'weights.badge_readonly': 'Public View (Read-Only)',
            'weights.overview_title': 'Risk Tiers at a Glance (SHD-Audit v2.1)',
            'weights.appeal_btn': 'Whitelist Appeal / Manual Review',
            'weights.card_clean_title': 'Clean',
            'weights.card_clean_sub': 'Normal Range',
            'weights.card_clean_desc': 'All core stats look normal.',
            'weights.card_watch_title': 'Watchlist',
            'weights.card_watch_sub': 'Elevated Stats',
            'weights.card_watch_desc': 'One stat runs high; common for veterans and heavy farmers.',
            'weights.card_susp_title': 'Suspicious',
            'weights.card_susp_sub': 'Review Recommended',
            'weights.card_susp_desc': 'One stat is way off or multiple stats look off; worth a manual check.',
            'weights.card_high_title': 'High Risk',
            'weights.card_high_sub': 'Extreme Outlier',
            'weights.card_high_desc': 'Hit an extreme cutoff or multiple red flags.',
            'weights.card_wl_title': 'Verified Whitelist',
            'weights.card_wl_badge': 'Forced 0.0',
            'weights.card_wl_sub': 'Manually Cleared',
            'weights.card_wl_desc': 'Cleared after gameplay review (original score kept internally; excluded from risk stats).',
            'weights.acc1_title': '1. Core Scoring Rules',
            'weights.acc1_c1_title': '1,600 Headshots/hr Auto-Flag',
            'weights.acc1_c1_desc': 'At 1,600+ headshots/hr, the account is auto-flagged as High Risk (at least 85 pts), even for Skill or Oxidizer builds.',
            'weights.acc1_c2_title': 'Headshots/hr Score Brackets',
            'weights.acc1_c2_desc': '< 600: 0 pts; 600–699: 10 pts; 700–999: 20 pts; 1,000–1,299: 35 pts (no extra headshot rate bonus); 1,300+: 45 pts.',
            'weights.acc1_c3_title': 'Skill / Oxidizer Build Protection',
            'weights.acc1_c3_desc': 'When headshot rate is < 1.5% and bodyshots are 100x+ headshots, the 1,300 HS/hr combo High-Risk check is skipped, though 1,600+ HS/hr still triggers.',
            'weights.acc1_c4_title': 'AFK Farm Minimum Score',
            'weights.acc1_c4_desc': 'When NPC kills/hr >= 1,000, loot pickup rate < 5.0%, and headshot rate < 2.0%, score starts at 50 pts (Suspicious) without downgrading High Risk.',
            'weights.acc_ref_title': '2. Practical Data Reference',
            'weights.t1_ref_heading': 'Table 1: 178,543 Public Shooting Samples by Headshot Tier',
            'weights.t1_ref_intro': 'Stats from 178,543 public player shooting samples in alexanderthegreat96/isac-ml, showing why 1,000 HS/h is Watchlist while 1,600 HS/h is High Risk:',
            'weights.t1_col_hs': 'Headshots / Hour Tier',
            'weights.t1_col_rate': 'Flagged Rate in Sample (Raw / Weighted)',
            'weights.t1_col_action': 'SHD-Audit v2.1 Handling',
            'weights.t1_r1_hs': '< 700',
            'weights.t1_r1_rate': '~0.4% (Weighted 0.6%)',
            'weights.t1_r1_act': '0–20 pts (Mostly Clean)',
            'weights.t1_r2_hs': '700 – 999',
            'weights.t1_r2_rate': '~18.0% (Weighted 39.1%)',
            'weights.t1_r2_act': '20 pts (Single-metric veterans stay Clean)',
            'weights.t1_r3_hs': '1,000 – 1,299',
            'weights.t1_r3_rate': '~44.5% (Weighted 63.2%)',
            'weights.t1_r3_act': '35 pts (Watchlist yellow tier, not auto-red)',
            'weights.t1_r4_hs': '1,300 – 1,599',
            'weights.t1_r4_rate': '~51.4% (Weighted 66.6%)',
            'weights.t1_r4_act': '45 pts (Evaluated with other tracks)',
            'weights.t1_r5_hs': '>= 1,600',
            'weights.t1_r5_rate': '~58.6% – 80.3% (Weighted 70.6% – 83.1%)',
            'weights.t1_r5_act': '85 pts (Auto High Risk)',
            'weights.t2_ref_heading': 'Table 2: 6 Common Playstyle & Anomaly Examples (IDs Hidden)',
            'weights.t2_col_type': 'Build / Pattern (No Real IDs)',
            'weights.t2_col_feat': 'Key Metric Profile',
            'weights.t2_col_res': 'v2.1 Score & Tier',
            'weights.t2_col_why': 'Reasoning',
            'weights.t2_r1_type': 'Solo Legendary Veteran',
            'weights.t2_r1_feat': '3,000+ hrs / 1,076 HS/h / 16.6% Real HS Rate',
            'weights.t2_r1_res': '35 pts | Watchlist',
            'weights.t2_r1_why': 'Only HS/h exceeds 1,000 while other metrics are normal; buffered from redline false positives.',
            'weights.t2_r2_type': 'Oxidizer / Skill Build',
            'weights.t2_r2_feat': '1,170+ hrs / 859 HS/h / 0.41% Real HS Rate / 241.8 BS-to-HS',
            'weights.t2_r2_res': 'Protected | Not High Risk',
            'weights.t2_r2_why': 'Frequent skill hits inflate total hit count; recognized as a Skill build and exempted from the combo high-risk check.',
            'weights.t2_r3_type': 'One-Shot Sniper',
            'weights.t2_r3_feat': 'Real HS Rate >= 30% / < 600 HS/h / <= 1.5 HS per Kill',
            'weights.t2_r3_res': '0–10 pts | Clean',
            'weights.t2_r3_why': 'High precision with normal hourly kill and headshot volume; never penalized.',
            'weights.t2_r4_type': 'AFK Kill-Farm Pattern',
            'weights.t2_r4_feat': '>= 1,000 Kills/h / Loot Ratio < 5.0% / Real HS Rate < 2.0%',
            'weights.t2_r4_res': '50 pts | Suspicious',
            'weights.t2_r4_why': 'Extreme kill rate with near-zero looting and minimal headshots starts at 50 pts.',
            'weights.t2_r5_type': 'Extreme Single-Stat Headshots',
            'weights.t2_r5_feat': '2,800+ hrs / 1,610+ HS/h',
            'weights.t2_r5_res': '85 pts | High Risk',
            'weights.t2_r5_why': 'Exceeds the 1,600 HS/h cutoff; directly flagged as High Risk.',
            'weights.t2_r6_type': 'Extreme XP Anomaly',
            'weights.t2_r6_feat': '10M+ Open-World XP/h',
            'weights.t2_r6_res': '85 pts | High Risk',
            'weights.t2_r6_why': 'Triggers the extreme XP anomaly check; directly flagged as High Risk.',
            'weights.acc2_title': '3. Data Sources',
            'weights.acc2_ubi_desc': 'Live agent stats (playtime, headshot hits, weapon hits, NPC kills, XP, items looted, Dark Zone & Conflict stats).',
            'weights.acc2_proto_desc': 'Targeted loot and weekly escalation assignment source (Data: ProtoTrack.gg).',
            'weights.acc2_isac_desc': '178,543 public shooting samples used to calibrate headshot cutoffs; shooting metrics only, excluding XP, Loot, and DZ.',
            'weights.acc3_title': '4. How Scoring Runs (6 Steps)',
            'weights.acc3_s1_title': 'Step 1: Verified Whitelist First',
            'weights.acc3_s1_desc': 'If an agent is on the Verified Whitelist, the original score is kept internally while the public tier is set to Clean (0.0 pts) and excluded from anomaly stats.',
            'weights.acc3_s2_title': 'Step 2: Under 10h Skip',
            'weights.acc3_s2_desc': 'Accounts under 10 total hours have too little data and are shown as Clean (0.0 pts).',
            'weights.acc3_s3_title': 'Step 3: 4 Auto High-Risk Triggers',
            'weights.acc3_s3_desc': 'Flags High Risk (at least 85 pts) if any holds: (1) 1,600+ HS/h; (2) 1,000+ HS/h with >= 30% HS rate or BS-to-HS < 2.0; (3) 1,300+ HS/h with other tracks >= 8 pts (skipped if Skill Protection applies); (4) Long-term extreme XP (50+ PvE hrs, 12M+ XP/h, and very low kills/h or extreme XP per kill).',
            'weights.acc3_s4_title': 'Step 4: Skill / Oxidizer Protection',
            'weights.acc3_s4_desc': 'Checked before Step 3 combo check: if HS rate < 1.5% and body-to-headshot ratio is 100+, condition (3) is skipped.',
            'weights.acc3_s5_title': 'Step 5: AFK Farm Minimum Score',
            'weights.acc3_s5_desc': 'When NPC kills/hr >= 1,000, loot pickup rate < 5.0%, and HS rate < 2.0%, score starts at 50 pts (Suspicious) without downgrading High Risk.',
            'weights.acc3_s6_title': 'Step 6: 10–30h New-Agent Cap',
            'weights.acc3_s6_desc': 'Between 10 and 30 total hours, regular summed scores cap at 44.9 pts (Watchlist); Step 3 and Step 5 triggers still apply.',
            'weights.acc4_title': '5. Full Config (config/weights.yaml)',
            'weights.yaml_ro': 'YAML Read-Only',
            'weights.yaml_rw': 'YAML Hot-Reload',
            'weights.toast_reloaded': 'Settings reloaded from file',
            'weights.toast_reload_err': 'Reload failed: {msg}',
            'weights.toast_net_err': 'Network error: {msg}',
            'weights.btn_applying': 'Applying...',
            'weights.toast_saved': 'Settings saved and hot-reloaded!',
            'weights.toast_save_err': 'Save failed: {msg}',
            'weights.toast_save_exception': 'Error saving settings: {msg}',
            'weights.unknown_error': 'Unknown error',
            'weights.syntax_error': 'Syntax error',
            'weights.cosmetic_heading': 'Custom Title & Name Color Preview',
            'weights.cosmetic_notice': 'Visual cosmetics only — no effect on risk scoring. Discord members can sign in with Discord and bind their Ubisoft profile to customize styles directly on their stats page.',
            'weights.tab_weights': 'Scoring Rules',
            'weights.tab_titles': '18 Playstyle Titles',
            'weights.tab_preview': 'Cosmetic Preview',
            'weights.cosmetic_preview_label': 'Live Preview',
            'weights.cosmetic_name_input': 'Preview Agent Name',
            'weights.cosmetic_title_input': 'Preview Title Text',
            'weights.cosmetic_name_section': 'Name Color & Effect',
            'weights.cosmetic_badge_section': 'Custom Title Badge Effect',
            'weights.cosmetic_mode_none': 'Default White',
            'weights.cosmetic_mode_solid': 'Solid',
            'weights.cosmetic_mode_gradient': '2-Color Gradient',
            'weights.cosmetic_mode_holographic': 'Holographic',
            'weights.cosmetic_mode_preset': 'Classic Preset',
            'weights.cosmetic_copy_btn': 'Copy Config',
            'weights.cosmetic_copied': 'Copied!',
            'nav.discord_settings': 'Profile & Style Settings',
            'nav.discord_logout': 'Sign Out',
            'nav.admin_panel': 'Admin Panel',
            'nav.admin_entry': 'Admin Login',
            'index.claim_edit_btn': 'Customize Title & Effects',
            'index.claim_bind_btn': 'Claim Profile',
            'index.refresh_btn': 'Refresh Stats',
            'batch.clear_btn': 'Clear All',
            'batch.no_vr_badge': 'No Community Verification',
        },
    };

    // 18 Official Division 2 Playstyle Titles (keyed by backend code)
    const PLAYSTYLE_MAP = {
        SKILL_BUILD_OXIDIZER: {
            cat_zh: '核心戰鬥流派', cat_en: 'Core Combat Builds',
            zh: '⚡ 技能電工', en: '⚡ Skill / Oxidizer Build',
            rule_zh: '時均武器命中 ≥ 20,000 且真實爆頭率 < 5%，或技能擊殺佔 NPC 總擊殺 ≥ 15%',
            rule_en: 'Avg. weapon hits ≥ 20,000/h with true headshot rate < 5%, or skill kills ≥ 15% of total NPC kills',
            color: 'cyan',
        },
        STATUS_EFFECT_ECLIPSE: {
            cat_zh: '核心戰鬥流派', cat_en: 'Core Combat Builds',
            zh: '🔥 異常狀態師', en: '🔥 Status Effect Specialist',
            rule_zh: '燃燒＋流血＋電擊擊殺佔總 NPC 擊殺 ≥ 6%',
            rule_en: 'Burn + Bleed + Shock kills ≥ 6% of total NPC kills',
            color: 'sky',
        },
        HEADHUNTER_SNIPER: {
            cat_zh: '核心戰鬥流派', cat_en: 'Core Combat Builds',
            zh: '🎯 獵頭狙擊手', en: '🎯 Headhunter Sniper',
            rule_zh: '正常 (CLEAN) 評級下，爆頭擊殺佔比 ≥ 18%，或真實爆頭率 ≥ 12% 且時均爆頭 ≤ 699/h',
            rule_en: 'CLEAN rating with Headshot Kill ratio ≥ 18%, or Real HS% ≥ 12% and Headshots/h ≤ 699',
            color: 'indigo',
        },
        ALL_RED_STRIKER: {
            cat_zh: '核心戰鬥流派', cat_en: 'Core Combat Builds',
            zh: '💥 全火輸出手', en: '💥 All-Red DPS',
            rule_zh: '正常 (CLEAN) 評級下，暴擊率 ≥ 30% 且時均 NPC 擊殺 ≥ 80/h',
            rule_en: 'CLEAN rating with Critical Hit Rate ≥ 30% and NPC Kills/h ≥ 80',
            color: 'teal',
        },
        ROGUE_AGENT_REDACTED: {
            cat_zh: '暗區與 PvP', cat_en: 'Dark Zone & PvP',
            zh: '🛑 [已塗銷] 叛變特工', en: '🛑 [REDACTED] Rogue Agent',
            rule_zh: '暗區叛變總時間 > 5 小時',
            rule_en: 'Total Dark Zone Rogue time > 5h',
            color: 'rose',
        },
        DZ_VETERAN_HUNTER: {
            cat_zh: '暗區與 PvP', cat_en: 'Dark Zone & PvP',
            zh: '☠️ 暗區老獵人', en: '☠️ Dark Zone Veteran',
            rule_zh: '暗區累積時數 ≥ 50h 且暗區叛變特工擊殺 ≥ 30 次',
            rule_en: 'Dark Zone playtime ≥ 50h and ≥ 30 Rogue Agent kills in the Dark Zone',
            color: 'violet',
        },
        CONFLICT_VETERAN: {
            cat_zh: '暗區與 PvP', cat_en: 'Dark Zone & PvP',
            zh: '⚔️ 衝突戰老兵', en: '⚔️ Conflict Veteran',
            rule_zh: '衝突戰等級 ≥ Lv.50',
            rule_en: 'Conflict Rank ≥ Lv.50.',
            color: 'violet',
        },
        FACTION_BLACK_TUSK: {
            cat_zh: '四大派系成就', cat_en: 'Faction Milestones',
            zh: '🦅 潮汐鎮壓者', en: '🦅 Tidal Basin Pacifier',
            rule_zh: '黑色獠牙累積擊殺 ≥ 10,000 次',
            rule_en: 'Black Tusk kills ≥ 10,000.',
            color: 'slate',
        },
        FACTION_TRUE_SONS: {
            cat_zh: '四大派系成就', cat_en: 'Faction Milestones',
            zh: '🛡️ 國會光復者', en: '🛡️ Capitol Liberator',
            rule_zh: '真實之子累積擊殺 ≥ 10,000 次',
            rule_en: 'True Sons kills ≥ 10,000.',
            color: 'slate',
        },
        FACTION_OUTCASTS: {
            cat_zh: '四大派系成就', cat_en: 'Faction Milestones',
            zh: '☣️ 隔離區封鎖者', en: '☣️ Quarantine Enforcer',
            rule_zh: '流亡者累積擊殺 ≥ 10,000 次',
            rule_en: 'Outcasts kills ≥ 10,000.',
            color: 'slate',
        },
        FACTION_HYENAS: {
            cat_zh: '四大派系成就', cat_en: 'Faction Milestones',
            zh: '🐺 街頭清道夫', en: '🐺 Street Sweeper',
            rule_zh: '鬣狗累積擊殺 ≥ 10,000 次',
            rule_en: 'Hyenas kills ≥ 10,000.',
            color: 'slate',
        },
        MILLION_NPC_SLAYER: {
            cat_zh: '資歷與習慣彩蛋', cat_en: 'Veteran & Playstyle Milestones',
            zh: '💀 百萬人斬', en: '💀 Million-Kill Slayer',
            rule_zh: 'NPC 總擊殺數 ≥ 1,000,000 次',
            rule_en: 'Total NPC kills ≥ 1,000,000.',
            color: 'indigo',
        },
        WASHINGTON_FOSSIL: {
            cat_zh: '資歷與習慣彩蛋', cat_en: 'Veteran & Playstyle Milestones',
            zh: '🏛️ 華盛頓活化石', en: '🏛️ D.C. Living Fossil',
            rule_zh: '全生涯累積遊玩時數 ≥ 1,500 小時',
            rule_en: 'Total lifetime playtime ≥ 1,500 hours.',
            color: 'cyan',
        },
        COMMENDATION_COLLECTOR: {
            cat_zh: '資歷與習慣彩蛋', cat_en: 'Veteran & Playstyle Milestones',
            zh: '🎖️ 功勳收藏家', en: '🎖️ Commendation Collector',
            rule_zh: '功勳分數 ≥ 5,000 分',
            rule_en: 'Commendation score ≥ 5,000',
            color: 'teal',
        },
        BOUNTY_HUNTER: {
            cat_zh: '資歷與習慣彩蛋', cat_en: 'Veteran & Playstyle Milestones',
            zh: '📜 賞金獵人', en: '📜 Bounty Hunter',
            rule_zh: '懸賞任務完成數 ≥ 500 次',
            rule_en: 'Bounties completed ≥ 500.',
            color: 'sky',
        },
        GRENADE_MANIAC: {
            cat_zh: '資歷與習慣彩蛋', cat_en: 'Veteran & Playstyle Milestones',
            zh: '💣 爆破狂熱者', en: '💣 Demolition Maniac',
            rule_zh: '手榴彈擊殺數 ≥ 1,000 次',
            rule_en: 'Grenade kills ≥ 1,000.',
            color: 'sky',
        },
        EXOTIC_CRAFTER: {
            cat_zh: '資歷與習慣彩蛋', cat_en: 'Veteran & Playstyle Milestones',
            zh: '🛠️ 奇特鍛造師', en: '🛠️ Exotic Crafter',
            rule_zh: '奇特裝備製作數 ≥ 300 次',
            rule_en: 'Exotic items crafted ≥ 300.',
            color: 'cyan',
        },
        LOOT_HOARDER: {
            cat_zh: '資歷與習慣彩蛋', cat_en: 'Veteran & Playstyle Milestones',
            zh: '📦 拾荒倉鼠', en: '📦 Loot Hoarder',
            rule_zh: '總時數 ≥ 50h 且拾取物品數佔 NPC 擊殺比 ≥ 15%',
            rule_en: 'Playtime ≥ 50h and Looted Items / NPC Kills ratio ≥ 15%.',
            color: 'slate',
        },
    };

    const TRACK_NAMES_EN = {
        1: 'Headshots/hr & Real Headshot Rate',
        2: 'Abnormal XP Gain Rate',
        3: 'Kill & Output Efficiency',
        4: 'True PvP Anomaly',
    };

    const PR_METRIC_EN = {
        headshots_per_hour: 'Headshots / Hour',
        kills_per_hour: 'NPC Kills / Hour',
        real_hs_hit_rate: 'Real Headshot Rate',
        xp_per_hour: 'Open World XP / Hour',
    };

    const FILTER_TAG_EN = {
        TOXIC_DZ_PVE_FILTERED: {
            badge: '[Toxic DZ Filter] PvE Dark Zone pattern detected; Track 4 excluded',
            desc: 'Conflict Rank 0, PvP XP 0, and minimal Rogue kills indicate PvE Dark Zone NPC misattribution. Track 4 is forced to 0.',
        },
        DATA_INTEGRITY_ANOMALY: {
            badge: '[Data Integrity Notice] Headshot kills exceed weapon headshot hits',
            desc: 'Ubisoft API counter anomaly detected; treat raw headshot counters with caution.',
        },
        HEADSHOT_RATE_CHEATER: {
            badge: '[Hard Redline] Extreme Headshots/hr Threshold Triggered',
            desc: 'Sustained lifetime headshots per hour significantly exceed human gameplay ceilings.',
        },
        EXTREME_XP_ANOMALY: {
            badge: '[Extreme XP Anomaly] High-Risk Override Triggered',
            desc: 'Simultaneously meets long-term PvE playtime (≥ 50h), extreme XP rate (≥ 12,000,000 XP/h), and severe combat participation imbalance (NPC kills/h < 30 or XP/kill ≥ 250,000). Directly classified as HIGH_RISK regardless of Track 2\'s 20-point cap.',
        },
        SKILL_HIT_INFLATION: {
            badge: '[Skill / Oxidizer Protection] Headshot rate < 1.5% and Body/HS ratio > 100; skipped composite high-risk check',
            desc: 'Low weapon headshot rate (< 1.5%) with high body-to-headshot ratio (> 100x), matching skill or Oxidizer hit patterns. Skipped the 1,300/hr composite high-risk check (1,600/hr hard redline still applies).',
        },
        WHITELIST_OVERRIDE: {
            badge: '[Whitelisted] Cleared via manual / live-play review',
            desc: 'Cleared via manual or live-play review. Raw calculated score is preserved internally and displayed as Clean (0.0) publicly.',
        },
        LOW_PLAYTIME_EXEMPT: {
            badge: '[Low Playtime Exempt] Total playtime < 10h; exempt from risk scoring',
            desc: 'Account total playtime is under 10h. Fully exempt from risk scoring due to insufficient sample size.',
        },
        LOW_PLAYTIME_WATCHLIST: {
            badge: '[10–30h New-Player Protection] General score capped at Watchlist',
            desc: 'Account total playtime is within the 10–30h new-player window. General additive score is capped at Watchlist, while direct hard-redline or AFK-farm triggers remain unaffected.',
        },
        AFK_KILL_FARM: {
            badge: '[AFK Farm Pattern] High kills/hr with low loot pickup and low headshot rate',
            desc: 'High NPC kills/hr (>= 1,000), low loot pickup rate (< 5.0%), and low headshot rate (< 2.0%); score starts at Suspicious floor.',
        },
    };

    function t(key, vars) {
        const table = DICT[currentLang] || DICT['zh-TW'];
        let val = table[key] !== undefined ? table[key] : (DICT['zh-TW'][key] !== undefined ? DICT['zh-TW'][key] : key);
        if (vars && typeof val === 'string') {
            Object.keys(vars).forEach(k => {
                val = val.replace(new RegExp(`\\{${k}\\}`, 'g'), String(vars[k]));
            });
        }
        return val;
    }

    function localizePlaystyleTag(tag) {
        if (!tag) return { label: '', description: '' };
        // Admin-granted permanent custom titles stay verbatim
        if (tag.is_custom) {
            return { label: tag.label || '', description: tag.description || '' };
        }
        const meta = PLAYSTYLE_MAP[tag.code];
        if (!meta) {
            return { label: tag.label || '', description: tag.description || '' };
        }
        if (currentLang === 'en') {
            return {
                label: meta.en,
                description: meta.rule_en,
            };
        }
        return {
            label: tag.label || meta.zh,
            description: tag.description || meta.rule_zh,
        };
    }

    function getPlaystyleCatalog() {
        return Object.keys(PLAYSTYLE_MAP).map(code => {
            const m = PLAYSTYLE_MAP[code];
            return {
                code,
                category: currentLang === 'en' ? m.cat_en : m.cat_zh,
                label: currentLang === 'en' ? m.en : m.zh,
                rule: currentLang === 'en' ? m.rule_en : m.rule_zh,
                color: m.color,
            };
        });
    }

    function localizeTrack(track) {
        if (!track) return { name: '', indicator: '', formula: '' };
        if (currentLang !== 'en') {
            return {
                name: track.name || '',
                indicator: track.indicator_value || '',
                formula: track.formula || '',
            };
        }
        const name = TRACK_NAMES_EN[track.track_id] || track.name || '';
        if (Number(track.track_id) === 2 && track.meta) {
            const m = track.meta;
            const totalH = (m.ow_xp_ph > 0 || m.clan_xp_ph > 0) ? 999 : 0;
            let indicator = String(track.indicator_value || '')
                .replace(/開放世界/g, 'Open World')
                .replace(/戰隊/g, 'Clan');
            if (track.score === 0 && String(track.formula || '').includes('未滿')) {
                return {
                    name,
                    indicator,
                    formula: `Total playtime below minimum threshold; excluded from scoring (0/${track.max_score})`,
                };
            }
            const owPh = Number(m.ow_xp_ph || 0).toLocaleString('en-US', { maximumFractionDigits: 0 });
            const clPh = Number(m.clan_xp_ph || 0).toLocaleString('en-US', { maximumFractionDigits: 0 });
            let formula = `Baseline: Open World < 2,000,000 XP/h | Clan < 10,000,000 XP/h; Actual: OW ${owPh} XP/h | Clan ${clPh} XP/h (Track 2 Score: ${track.score}/${track.max_score})`;
            if (track.score > 0) {
                const hasLoot = m.items_looted !== null && m.items_looted !== undefined;
                const lootStr = hasLoot
                    ? `, Looted ${Number(m.items_looted).toLocaleString('en-US')} (${Number(m.items_looted_per_hour || 0).toFixed(1)}/h)`
                    : '';
                formula += `; Context: PvE ${Number(m.pve_hours || 0).toFixed(1)}h, NPC Kills ${Number(m.kills_per_hour || 0).toFixed(1)}/h, Hits ${Number(m.hits_per_hour || 0).toLocaleString('en-US', { maximumFractionDigits: 0 })}/h${lootStr}`;
            }
            return { name, indicator, formula };
        }
        let indicator = String(track.indicator_value || '')
            .replace(/爆頭\/h/g, 'HS/h')
            .replace(/殺\/h/g, 'Kills/h')
            .replace(/開放世界/g, 'Open World')
            .replace(/戰隊/g, 'Clan')
            .replace(/已過濾\s*\(0\s*分\)/g, 'Filtered (0 pts)')
            .replace(/未達門檻/g, 'Normal');
        let formula = String(track.formula || '')
            .replace(/時均爆頭/g, 'HS/h')
            .replace(/真實爆頭率/g, 'Real HS%')
            .replace(/正常/g, 'Normal')
            .replace(/判斷依據\s*(\d+)\s*得分/g, 'Track $1 Score')
            .replace(/開放世界經驗/g, 'OW XP')
            .replace(/戰隊經驗/g, 'Clan XP')
            .replace(/取較高分/g, 'Higher Score')
            .replace(/NPC 擊殺/g, 'NPC Kills')
            .replace(/得分/g, 'Score')
            .replace(/觸發毒性暗區 PvE 過濾器，強制歸零/g, 'Toxic DZ PvE filter active; forced to 0')
            .replace(/暗區每小時 PvP 擊殺/g, 'DZ PvP Kills/h')
            .replace(/叛變每小時擊殺/g, 'Rogue Kills/h')
            .replace(/分/g, 'pts');
        return { name, indicator, formula };
    }

    function localizeFilterTag(tag, report) {
        if (!tag || currentLang !== 'en') {
            return {
                badge_text: (tag && tag.badge_text) || '',
                description: (tag && tag.description) || '',
            };
        }
        if (tag.flag === 'EXTREME_XP_ANOMALY' && report && report.scoring && Array.isArray(report.scoring.tracks)) {
            const t2 = report.scoring.tracks.find(t => Number(t.track_id) === 2);
            if (t2 && t2.meta) {
                const m = t2.meta;
                const xpVal = Number(m.higher_xp || 0);
                const xpStr = xpVal >= 1e9
                    ? `${(xpVal / 1e9).toFixed(2)}B XP`
                    : (xpVal >= 1e6 ? `${(xpVal / 1e6).toFixed(1)}M XP` : `${xpVal.toLocaleString('en-US')} XP`);
                const srcLbl = m.is_clan_higher ? 'Clan cumulative ' : 'cumulative ';
                const xpKillStr = m.xp_per_kill !== null && m.xp_per_kill !== undefined
                    ? `~${Number(m.xp_per_kill) >= 1e6 ? (Number(m.xp_per_kill) / 1e6).toFixed(2) + 'M' : Math.round(Number(m.xp_per_kill) / 1e3) + 'K'} XP/kill`
                    : 'no NPC kills recorded';
                const hasLoot = m.items_looted !== null && m.items_looted !== undefined;
                const lootStr = hasLoot
                    ? `, looted ${Number(m.items_looted).toLocaleString('en-US')} (${Number(m.items_looted_per_hour || 0).toFixed(1)}/h)`
                    : '';
                return {
                    badge_text: `[Extreme XP Anomaly] PvE ${Number(m.pve_hours || 0).toFixed(1)}h ${srcLbl}${xpStr} (~${Number(m.higher_shd_equiv || 0).toLocaleString('en-US')} SHD, avg ${(Number(m.higher_xp_ph || 0) / 1e6).toFixed(2)}M XP/h, ${xpKillStr}), yet kills only ${Number(m.kills_per_hour || 0).toFixed(1)}/h, hits ${Number(m.hits_per_hour || 0).toLocaleString('en-US', { maximumFractionDigits: 0 })}/h${lootStr} — far beyond what the 1,000 SHD (700M XP) official XP event cap can explain; suspected XP exploit / carry lobby / AFK macro`,
                    description: FILTER_TAG_EN.EXTREME_XP_ANOMALY.desc,
                };
            }
        }
        if (tag.flag === 'SKILL_HIT_INFLATION' && report && report.player) {
            const p = report.player;
            const hsRate = Number(p.real_hs_hit_rate || 0).toFixed(2);
            const bsRatio = Number(p.bs_to_hs_ratio || 0).toFixed(1);
            return {
                badge_text: `[Skill / Oxidizer Protection] Headshot rate ${hsRate}% < 1.5% and Body/HS ratio ${bsRatio} > 100; skipped composite high-risk check`,
                description: `Weapon headshot rate is only ${hsRate}% (< 1.5%) and body hits are ${bsRatio}x headshot hits (> 100x), matching skill or Oxidizer hit patterns. Skipped the 1,300/hr composite high-risk check (1,600/hr hard redline still applies).`,
            };
        }
        if (tag.flag === 'WHITELIST_OVERRIDE') {
            const rawVal = report && report.scoring ? Number(report.scoring.raw_score || 0).toFixed(1) : null;
            const rawSuffix = rawVal !== null ? ` (Raw score: ${rawVal})` : '';
            const rawText = rawVal !== null ? ` (${rawVal})` : '';
            return {
                badge_text: `[Whitelisted] Cleared via manual / live-play review${rawSuffix}`,
                description: `Cleared via manual or live-play review. Raw calculated score${rawText} is preserved internally and displayed as Clean (0.0) publicly.`,
            };
        }
        if (tag.flag === 'LOW_PLAYTIME_EXEMPT' && report && report.player) {
            const hrs = Number(report.player.total_playtime_hours || 0).toFixed(1);
            return {
                badge_text: `[Low Playtime Exempt] Total playtime ${hrs}h < 10h; exempt from risk scoring`,
                description: `Account total playtime is only ${hrs}h (< 10h). Fully exempt from risk scoring due to insufficient sample size.`,
            };
        }
        if (tag.flag === 'LOW_PLAYTIME_WATCHLIST' && report && report.player) {
            const hrs = Number(report.player.total_playtime_hours || 0).toFixed(1);
            return {
                badge_text: `[10–30h New-Player Protection] Playtime ${hrs}h; general score capped at 44.9`,
                description: `Account total playtime is ${hrs}h (10–30h new-player window). General additive score is capped at 44.9 (Watchlist), while direct hard-redline or AFK-farm triggers remain unaffected.`,
            };
        }
        if (tag.flag === 'AFK_KILL_FARM' && report && report.player) {
            const p = report.player;
            const kph = Number(p.kills_per_hour || 0).toLocaleString('en-US', { minimumFractionDigits: 1, maximumFractionDigits: 1 });
            const hsRate = Number(p.real_hs_hit_rate || 0).toFixed(2);
            return {
                badge_text: `[AFK Farm Pattern] Kills ${kph}/h, Headshot rate ${hsRate}%`,
                description: `NPC kills ${kph}/h (>= 1,000), low loot pickup rate (< 5.0%), and headshot rate ${hsRate}% (< 2.0%); score starts at Suspicious floor.`,
            };
        }
        const mapped = FILTER_TAG_EN[tag.flag];
        if (mapped) {
            return { badge_text: mapped.badge, description: mapped.desc };
        }
        return {
            badge_text: tag.badge_text || tag.title || '',
            description: tag.description || '',
        };
    }

    const RATE_ALERT_EN = {
        HEADSHOTS_PER_HOUR_CHEATER: {
            CRITICAL: '[Redline Alert] Headshots/hr reached 1,600+ hard redline',
            WARNING: '[Extreme Anomaly] Headshots/hr reached 1,300+ (+45 pts)',
        },
        HEADSHOTS_PER_HOUR_SUSPECT: {
            WARNING: '[Elevated Data] Headshots/hr in 1,000–1,299 range (+35 pts)',
            INFO: '[Elevated Rate] Headshots/hr in 700–999 range (+20 pts)',
        },
        HEADSHOTS_PER_HOUR_BORDERLINE: {
            INFO: 'Slightly elevated headshots/hr (600–699/hr)',
        },
        XP_PER_HOUR_CRITICAL: {
            CRITICAL: 'Extreme Open-World XP Rate Anomaly',
        },
        XP_PER_HOUR_WARN: {
            WARNING: 'High Open-World XP Rate',
        },
    };

    function localizeRateAlert(alert) {
        if (!alert) return { title: '', value: '' };
        const rawTitle = String(alert.title || '');
        const rawVal = String(alert.value || '');
        if (currentLang !== 'en') {
            return { title: rawTitle, value: rawVal };
        }
        const byCode = RATE_ALERT_EN[alert.code] || null;
        const level = String(alert.level || '').toUpperCase();
        const title = (byCode && (byCode[level] || byCode.WARNING || byCode.CRITICAL || byCode.INFO)) || rawTitle;
        const value = rawVal
            .replace(/次\/小時/g, ' HS/hr')
            .replace(/XP\/小時/g, 'XP/hr')
            .replace(/殺\/日/g, ' kills/day');
        return { title, value };
    }

    function localizePrMetric(key, fallbackZh) {
        if (currentLang === 'en' && PR_METRIC_EN[key]) return PR_METRIC_EN[key];
        return fallbackZh || key;
    }

    function localizeError(msg) {
        const s = String(msg || '');
        if (currentLang !== 'en') return s;
        if (s.includes('批次查詢過於頻繁') || s.includes('批次掃描過於頻繁')) {
            const m = s.match(/(\d+)\s*秒/);
            return m ? `Batch scan rate limit reached. Please retry in ${m[1]}s.` : 'Batch scan rate limit reached. Please try again later.';
        }
        if (s.includes('查詢過於頻繁')) {
            const m = s.match(/(\d+)\s*秒/);
            return m ? `Too many live lookups from your IP. Please retry in ${m[1]}s (cached lookups are unlimited).` : 'Too many live lookups. Please try again shortly.';
        }
        if (s.includes('剛剛已更新')) {
            const m = s.match(/(\d+)\s*秒/);
            return m ? `Recently refreshed. Please retry in ${m[1]}s.` : 'Recently refreshed. Please wait before refreshing again.';
        }
        if (s.includes('皆找不到') || s.includes('查無') || s.includes('找不到')) {
            return 'Agent not found across PC / PlayStation / Xbox. Please check spelling (watch I / l / 1 and O / 0).';
        }
        if (s.includes('系統憑證維護中')) {
            return 'Cloud credentials are temporarily under maintenance. Cached records remain available.';
        }
        if (s.includes('每小時最多') || s.includes('舉報過於頻繁')) {
            const m = s.match(/(\d+)\s*秒/);
            return m ? `Report rate limit reached (max 3/hour per IP). Please retry in ${m[1]}s.` : 'Report rate limit reached (max 3/hour per IP). Please try again later.';
        }
        if (s.includes('佐證')) {
            return 'Please provide valid http:// or https:// evidence URLs.';
        }
        return s;
    }

    function applyDOM(root) {
        const scope = root || document;
        document.documentElement.setAttribute('lang', currentLang);
        scope.querySelectorAll('[data-i18n]').forEach(el => {
            const key = el.getAttribute('data-i18n');
            if (!key) return;
            const translated = t(key);
            if (translated !== key || !el.textContent.trim()) {
                el.textContent = translated;
            }
        });
        scope.querySelectorAll('[data-i18n-placeholder]').forEach(el => {
            const key = el.getAttribute('data-i18n-placeholder');
            if (!key) return;
            const translated = t(key);
            if (translated !== key || !el.getAttribute('placeholder')) {
                el.setAttribute('placeholder', translated);
            }
        });
        scope.querySelectorAll('[data-i18n-title]').forEach(el => {
            const key = el.getAttribute('data-i18n-title');
            if (!key) return;
            const translated = t(key);
            if (translated !== key || !el.getAttribute('title')) {
                el.setAttribute('title', translated);
            }
        });
        scope.querySelectorAll('[data-lang-opt]').forEach(btn => {
            const opt = btn.getAttribute('data-lang-opt');
            const isActive = opt === currentLang;
            const isCompact = Boolean(btn.closest('#mobile-nav-menu'));
            const padCls = isCompact ? 'px-2.5 py-1' : 'h-full px-2.5';
            btn.className = isActive
                ? `${padCls} rounded transition cursor-pointer bg-[#FF6B00] text-[#090C10] font-black`
                : `${padCls} rounded transition cursor-pointer text-slate-400 hover:text-white`;
        });
    }

    function setLang(lang, opts) {
        const norm = normalizeLang(lang) || 'zh-TW';
        currentLang = norm;
        try { localStorage.setItem(STORAGE_KEY, norm); } catch (_) {}
        if (!opts || opts.updateUrl !== false) {
            try {
                const url = new URL(window.location.href);
                if (url.searchParams.has('lang') || norm === 'en') {
                    url.searchParams.set('lang', norm);
                    window.history.replaceState({}, '', url.toString());
                }
            } catch (_) {}
        }
        applyDOM(document);
        window.dispatchEvent(new CustomEvent('shd:langchange', { detail: { lang: currentLang } }));
    }

    function toggleLang() {
        setLang(currentLang === 'en' ? 'zh-TW' : 'en');
    }

    window.SHD_I18N = {
        getLang: () => currentLang,
        isEn: () => currentLang === 'en',
        setLang,
        toggleLang,
        t,
        applyDOM,
        localizePlaystyleTag,
        getPlaystyleCatalog,
        localizeTrack,
        localizeFilterTag,
        localizeRateAlert,
        localizePrMetric,
        localizeError,
        PLAYSTYLE_MAP,
    };

    function finishPendingI18n() {
        applyDOM(document);
        document.documentElement.classList.remove('i18n-pending');
    }

    setTimeout(() => {
        document.documentElement.classList.remove('i18n-pending');
    }, 300);

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', finishPendingI18n);
    } else {
        finishPendingI18n();
    }
})();
