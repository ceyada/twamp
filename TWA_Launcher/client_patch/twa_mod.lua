-- Total War: Arena — Open Multiplayer In-Game Mode & Multi-Map Filter (`twa_mod.lua` v1.7.5)
-- Runs inside frontend_scripted.lua's Lua 5.1 environment via `twa_mod.dll`.
-- Provides:
--   1. Live Mode Checkboxes (`Territory` / `Classic`) next to PLAY
--   2. Native `[ MAPS: All (16) v ]` button that opens a full in-game 16-map checkbox submenu
--      (All 16 / New 4 / Individual map checkboxes / Done)
--   3. Compact 4-hex bitmask sync via `/v2/rpc/queue_modes?unwrap` (works with server intersection matchmaking!)
--   4. Live Online & Queue status indicator, auto-localized RU / EN / ES

local CANONICAL_MAPS = {
  {key = "rubicon",             bit = 0,  ru = "Рубикон",          en = "Rubicon",         es = "Rubicón",          hidden = false},
  {key = "oasis",               bit = 1,  ru = "Оазис (нов.)",     en = "Oasis (new)",     es = "Oasis (nuevo)",    hidden = true},
  {key = "changban",            bit = 2,  ru = "Чанбань (нов.)",   en = "Changban (new)",  es = "Changban (nuevo)", hidden = true},
  {key = "vesuvius",            bit = 3,  ru = "Везувий (нов.)",   en = "Vesuvius (new)",  es = "Vesubio (nuevo)",  hidden = true},
  {key = "mycale",              bit = 4,  ru = "Микале (нов.)",    en = "Mycale (new)",    es = "Mícala (nuevo)",   hidden = true},
  {key = "salernum",            bit = 5,  ru = "Салернум",         en = "Salernum",        es = "Salerno",          hidden = false},
  {key = "alps",                bit = 6,  ru = "Альпы",            en = "Alps",            es = "Alpes",            hidden = false},
  {key = "thermopylae",         bit = 7,  ru = "Фермопилы",        en = "Thermopylae",     es = "Termópilas",       hidden = false},
  {key = "marathon",            bit = 8,  ru = "Марафон",          en = "Marathon",        es = "Maratón",          hidden = false},
  {key = "teutoburg_forest",    bit = 9,  ru = "Тевтобург",        en = "Teutoburg",       es = "Teutoburgo",       hidden = false},
  {key = "capitoline_hill",     bit = 10, ru = "Капитолий",        en = "Capitoline",      es = "Capitolio",        hidden = false},
  {key = "capua",               bit = 11, ru = "Капуя",            en = "Capua",           es = "Capua",            hidden = false},
  {key = "gergovia",            bit = 12, ru = "Герговия",         en = "Gergovia",        es = "Gergovia",         hidden = false},
  {key = "germania",            bit = 13, ru = "Германия",         en = "Germania",        es = "Germania",         hidden = false},
  {key = "hadrians_wall",       bit = 14, ru = "Вал Адриана",      en = "Hadrian's Wall",  es = "Muro de Adriano",  hidden = false},
  {key = "passage_of_augustus", bit = 15, ru = "Перевал Августа",  en = "Passage of Aug.", es = "Paso de Augusto",  hidden = false},
}

local ALL_MASK = 65535 -- 0xFFFF (16 maps)
local HIDDEN_MASK = 30 -- bits 1,2,3,4 (oasis, changban, vesuvius, mycale)
local POW2 = {1, 2, 4, 8, 16, 32, 64, 128, 256, 512, 1024, 2048, 4096, 8192, 16384, 32768}

local function has_bit(mask, bit_idx)
  local p = POW2[bit_idx + 1]
  if not p then return false end
  return math.floor((mask or 0) / p) % 2 == 1
end

local function mask_and(a, b)
  local res = 0
  for i = 0, 15 do
    if has_bit(a, i) and has_bit(b, i) then res = res + POW2[i + 1] end
  end
  return res
end

local function popcount(mask)
  local c = 0
  for i = 0, 15 do
    if has_bit(mask, i) then c = c + 1 end
  end
  return c
end

local function parse_hex_mask(hex_str, fallback)
  if type(hex_str) ~= "string" or hex_str == "" then return fallback or ALL_MASK end
  local n = tonumber(hex_str, 16)
  if not n or n <= 0 then return fallback or ALL_MASK end
  return math.floor(n) % 65536
end

local function fmt_hex_mask(mask)
  local m = math.floor(mask or ALL_MASK) % 65536
  if m <= 0 then m = ALL_MASK end
  return string.format("%04x", m)
end

local function detect_lang()
  if not m_root then return "en" end
  local top = m_root:Find("top_frame")
  for _, cname in ipairs({"play_button", "armies_tab", "shop_tab", "replays_tab"}) do
    local c = top and UIComponent(top):Find(cname)
    if c then
      local ok, txt = pcall(function() return UIComponent(c):GetStateText() end)
      if ok and type(txt) == "string" and txt ~= "" then
        if txt:find("\208") or txt:find("\209") then
          return "ru"
        end
        local up = txt:upper()
        if up:find("JUGAR") or up:find("EJERC") or up:find("TIENDA") or up:find("REPETIC") or txt:find("\195") then
          return "es"
        end
      end
    end
  end
  return "en"
end

local function get_lang()
  if not twa_lang_code then
    local ok, res = pcall(detect_lang)
    twa_lang_code = (ok and type(res) == "string") and res or "en"
  end
  return twa_lang_code
end

local function tr(ru_s, en_s, es_s)
  local l = get_lang()
  if l == "ru" then return ru_s end
  if l == "es" then return es_s end
  return en_s
end

local function map_label(entry)
  local l = get_lang()
  if l == "ru" then return entry.ru end
  if l == "es" then return entry.es end
  return entry.en
end

local function map_short_name(entry)
  local raw = map_label(entry)
  return raw:gsub(" %(нов%.%)$", ""):gsub(" %(new%)$", ""):gsub(" %(nuevo%)$", "")
end

local function count_matches(body, pattern)
  local n = 0
  for _ in body:gmatch(pattern) do n = n + 1 end
  return n
end

local function queued_in(modes, mode)
  return tonumber(modes:match('"' .. mode .. '":(%d+)')) or 0
end

local function queue_text(body)
  local queue = body:match('"queue":(%b{})')
  local players = queue and tonumber(queue:match('"players":(%d+)'))
  if not players then return nil end
  local online = tonumber(body:match('"online":(%d+)'))
  local territory, annihilation = count_matches(body, '"mode":"territory"'), count_matches(body, '"mode":"annihilation"')
  local modes = body:match('"modes":(%b{})') or ""
  local l = get_lang()
  if l == "ru" then
    local text = string.format("%d в очереди", players)
    if online then text = string.format("%d онлайн, ", online) .. text end
    local tip = string.format(
      "Боёв идёт: %d\nТерритория (респавн): %d в очереди, %d боёв\nКлассика (1 жизнь): %d в очереди, %d боёв",
      territory + annihilation, queued_in(modes, "territory"), territory, queued_in(modes, "annihilation"), annihilation
    )
    return text, tip
  elseif l == "es" then
    local text = string.format("%d en cola", players)
    if online then text = string.format("%d en línea, ", online) .. text end
    local tip = string.format(
      "Batallas activas: %d\nTerritorio (reaparición): %d en cola, %d batallas\nClásico (1 vida): %d en cola, %d batallas",
      territory + annihilation, queued_in(modes, "territory"), territory, queued_in(modes, "annihilation"), annihilation
    )
    return text, tip
  end
  local text = string.format("%d queued", players)
  if online then text = string.format("%d online, ", online) .. text end
  return text, string.format(
    "Battles: %d\nTerritory (Respawn): %d in queue, %d battles\nClassic (1 Life): %d in queue, %d battles",
    territory + annihilation, queued_in(modes, "territory"), territory, queued_in(modes, "annihilation"), annihilation
  )
end

local function x_of(name)
  local top = m_root:Find("top_frame")
  local c = top and UIComponent(top):Find(name)
  if not c then error("no " .. name) end
  return (UIComponent(c):Position())
end

TWA_DROPDOWN_END, TWA_CHAR_PX = 371, 8

local function adopt_from(template, holder_name, child_name)
  local top = m_root:Find("top_frame")
  if not top then error("no top_frame") end
  local existing_top = UIComponent(top):Find(child_name)
  if existing_top then
    return UIComponent(existing_top)
  end
  local holder = m_root:Find(holder_name) or m_root:CreateComponent(holder_name, template)
  local child = holder and UIComponent(holder):Find(child_name)
  if not child then error("no " .. child_name .. " in " .. template) end
  UIComponent(top):Adopt(child)
  UIComponent(holder):SetVisible(false)
  return UIComponent(child)
end

local function find_or_create(name, template, parent_comp)
  if parent_comp then
    local ex_p = parent_comp:Find(name)
    if ex_p then return ex_p end
  end
  local existing = m_root and m_root:Find(name)
  if existing then return existing end
  return m_root:CreateComponent(name, template)
end

local function label(text)
  if not twa_label then
    twa_label = adopt_from("ui/templates/stat_grouping_panel", "twa_queue_holder", "group_value")
    twa_log("twa label created")
  end
  twa_label:Resize(330, 26)
  local x, right = x_of("play_button") + TWA_DROPDOWN_END + 10, x_of("top_frame_right")
  if x + #text * TWA_CHAR_PX <= right - 10 then
    twa_label:MoveTo(x, 7)
  else
    twa_label:MoveTo(right + 10, 58)
  end
  twa_label:SetOpacity(255)
  twa_label:SetInteractive(true)
  return twa_label
end

local function safe_state(comp)
  if not comp then return "" end
  local ok, st = pcall(function() return comp:CurrentState() end)
  return (ok and type(st) == "string") and st or ""
end

-- Helper to style a native `basic_button` and keep text consistent across active/hover/down/inactive
local function set_basic_btn_text(btn, cache_key, full_txt, locked)
  if not btn then return end
  full_txt = tostring(full_txt or "")
  locked = (locked == true)
  if twa_btn_texts[cache_key] == full_txt then return end
  local cur_st = safe_state(btn)
  if cur_st == "" or cur_st == "NewState" then cur_st = "active" end
  for _, st in ipairs({"active", "hover", "down", "inactive"}) do
    pcall(function()
      btn:SetState(st)
      btn:SetStateText(full_txt)
    end)
  end
  pcall(function() btn:SetState(locked and "inactive" or cur_st) end)
  twa_btn_texts[cache_key] = full_txt
end

local function make_basic_btn(name, w, h, prio, parent_comp)
  local raw = find_or_create(name, "ui/templates/basic_button", parent_comp)
  if not raw then error("no basic_button for " .. name) end
  if parent_comp and not parent_comp:Find(name) then
    pcall(function() parent_comp:Adopt(raw) end)
  end
  local btn = UIComponent(raw)
  btn:PropagatePriority(prio or 100)
  btn:SetDockingPoint(0, 0)
  btn:Resize(w, h)
  btn:SetInteractive(true)
  btn:SetDisabled(false)
  btn:SetState("active")
  return btn
end

-- Battle Mode checkboxes (`Territory` / `Classic`)
TWA_TABS_END, TWA_BOX_STEP, TWA_PLAY_GAP, TWA_BOX_Y, TWA_BOX_Y_LOW = 640, 152, 8, 5, 48
local MODES = {
  {"territory", "Территория", "Territory", "Territorio"},
  {"annihilation", "Классика", "Classic", "Clásico"},
}

local function mode_display(mode_entry)
  return tr(mode_entry[2], mode_entry[3], mode_entry[4])
end

local function checkboxes()
  if not twa_boxes then
    twa_boxes = {}
    for _, mode in ipairs(MODES) do
      local box = find_or_create("twa_mode_" .. mode[1], "ui/templates/checkbox")
      if not box then twa_boxes = nil error("no checkbox template") end
      twa_boxes[mode[1]] = UIComponent(box)
      twa_boxes[mode[1]]:PropagatePriority(100)
    end
  end
  for _, mode in ipairs(MODES) do
    local box = twa_boxes[mode[1]]
    box:SetDockingPoint(0, 0)
    box:Resize(146, 36)
    box:SetInteractive(true)
    local lbl_raw = box:Find("label_tx")
    if lbl_raw then
      local lbl = UIComponent(lbl_raw)
      lbl:Resize(118, 36)
      lbl:SetInteractive(false)
    end
    if mode[1] == "territory" then
      box:SetTooltipText(tr(
        "Режим «Территория» (респавн отрядов и захват точек). Работает в PvP и против ИИ.",
        "Territory mode (unit respawn & capture points). Works in PvP and vs AI.",
        "Modo Territorio (reaparición de unidades y captura de puntos). Funciona en PvP y contra IA."
      ))
    else
      box:SetTooltipText(tr(
        "Режим «Классика» (1 жизнь, захват вражеской базы). Работает в PvP и против ИИ.",
        "Classic mode (1 life, capture enemy base). Works in PvP and vs AI.",
        "Modo Clásico (1 vida, captura de base enemiga). Funciona en PvP y contra IA."
      ))
    end
  end
  return twa_boxes
end

local function ticked(box)
  return safe_state(box):find("selected") ~= nil
end

local function set_box_checked(box, on, locked)
  if not box then return end
  on = (on == true)
  locked = (locked == true)
  local st = safe_state(box)
  local target = locked and (on and "selected_inactive" or "inactive") or (on and "selected" or "active")
  if (st:find("selected") ~= nil) ~= on or (locked and not st:find("inactive")) or (not locked and st:find("inactive")) then
    pcall(function() box:SetState(target) end)
  end
  pcall(function() box:SetDisabled(locked) end)
  pcall(function() box:SetInteractive(not locked) end)
end

-- Map Filter Toggle Button (`[ MAPS: All (16) v ]`)
local function map_button_caption()
  local en_mask = twa_enabled_mask or ALL_MASK
  local eff = mask_and(twa_selected_mask or ALL_MASK, en_mask)
  if eff == 0 then eff = en_mask end
  local sel_cnt = popcount(eff)
  local tot_cnt = popcount(en_mask)
  local arrow = twa_map_panel_open and " ▲" or " ▼"
  if sel_cnt >= tot_cnt then
    return tr(
      string.format("Карты: Все (%d)", tot_cnt),
      string.format("Maps: All (%d)", tot_cnt),
      string.format("Mapas: Todos (%d)", tot_cnt)
    ) .. arrow
  elseif sel_cnt == 1 then
    for _, entry in ipairs(CANONICAL_MAPS) do
      if has_bit(eff, entry.bit) then
        local prefix = tr("Карта: ", "Map: ", "Mapa: ")
        return prefix .. map_short_name(entry) .. arrow
      end
    end
  end
  return tr(
    string.format("Карты: %d / %d", sel_cnt, tot_cnt),
    string.format("Maps: %d / %d", sel_cnt, tot_cnt),
    string.format("Mapas: %d / %d", sel_cnt, tot_cnt)
  ) .. arrow
end

local function map_button()
  if not twa_map_btn then
    twa_map_btn = make_basic_btn("twa_map_btn", 232, 30, 120)
    twa_log("twa map selector button created")
  end
  set_basic_btn_text(twa_map_btn, "map_btn", map_button_caption(), twa_boxes_locked)
  if twa_map_panel_open then
    twa_map_btn:SetTooltipText("")
  else
    twa_map_btn:SetTooltipText(tr(
      "Открыть фильтр карт: выберите галочками все 16 карт или только любимые (вкл. Оазис, Чанбань, Везувий, Микале).\nСервер подбирает бои строго с учётом ваших галочек!",
      "Open Map Filter: tick all 16 maps or any subset (incl. Oasis, Changban, Vesuvius, Mycale).\nServer matchmaking intersects players' chosen modes & maps!",
      "Abrir filtro de mapas: marca los 16 mapas o tus favoritos (incl. Oasis, Changban, Vesubio, Mícala).\n¡El emparejamiento del servidor respeta tus mapas y modos elegidos!"
    ))
  end
  return twa_map_btn
end

-- In-Game Multi-Map Checkbox Submenu Panel (`twa_map_panel` + 3 quick buttons + 16 checkboxes)
local PANEL_W, PANEL_H = 426, 366

local function ensure_map_submenu()
  if not twa_map_panel then
    local bg = find_or_create("twa_map_panel", "ui/templates/background_for_dialogue_box")
    if not bg then error("no background_for_dialogue_box template") end
    twa_map_panel = UIComponent(bg)
    twa_map_panel:PropagatePriority(260)
    twa_map_panel:SetDockingPoint(0, 0)
    twa_map_panel:Resize(PANEL_W, PANEL_H)
    twa_map_panel:SetInteractive(true)
    twa_map_panel:SetVisible(false)

    -- Adopt all submenu controls as direct children of `twa_map_panel` so the panel background
    -- can NEVER draw over or steal clicks from any checkbox (especially #16 `passage_of_augustus`)!
    twa_btn_all = make_basic_btn("twa_btn_all", 118, 28, 270, twa_map_panel)
    twa_btn_hidden = make_basic_btn("twa_btn_hidden", 142, 28, 270, twa_map_panel)
    twa_btn_close = make_basic_btn("twa_btn_close", 122, 28, 270, twa_map_panel)
    twa_btn_all:SetVisible(false)
    twa_btn_hidden:SetVisible(false)
    twa_btn_close:SetVisible(false)

    twa_map_chks = {}
    for _, entry in ipairs(CANONICAL_MAPS) do
      local cname = "twa_mchk_" .. entry.key
      local cb = find_or_create(cname, "ui/templates/checkbox", twa_map_panel)
      if not cb then error("no checkbox for map " .. entry.key) end
      if not twa_map_panel:Find(cname) then
        pcall(function() twa_map_panel:Adopt(cb) end)
      end
      local c = UIComponent(cb)
      c:PropagatePriority(270)
      c:SetDockingPoint(0, 0)
      c:Resize(196, 34)
      c:SetInteractive(true)
      c:SetDisabled(false)
      local lbl_raw = c:Find("label_tx")
      if lbl_raw then
        local lbl = UIComponent(lbl_raw)
        lbl:Resize(166, 34)
        lbl:SetInteractive(false)
      end
      c:SetVisible(false)
      twa_map_chks[entry.bit] = c
    end
    -- Force Warscape `m_root` to immediately re-sort its child vector after setting `twa_map_panel` priority 260
    local zsent = find_or_create("twa_zsort_sentinel", "ui/templates/checkbox")
    if zsent then
      local zs = UIComponent(zsent)
      zs:SetVisible(false)
      zs:SetInteractive(false)
    end
    twa_log("twa map filter submenu ready (16 checkboxes adopted into panel)")
  end
  -- Refresh localized texts
  local tot = popcount(twa_enabled_mask or ALL_MASK)
  set_basic_btn_text(twa_btn_all, "btn_all", tr(string.format("Все (%d)", tot), string.format("All (%d)", tot), string.format("Todos (%d)", tot)), false)
  set_basic_btn_text(twa_btn_hidden, "btn_hid", tr("Новые (4)", "New (4)", "Nuevos (4)"), false)
  set_basic_btn_text(twa_btn_close, "btn_cls", tr("Готово", "Done", "Listo"), false)

  local en_mask = twa_enabled_mask or ALL_MASK
  for _, entry in ipairs(CANONICAL_MAPS) do
    local c = twa_map_chks[entry.bit]
    if c then
      local ltx = c:Find("label_tx")
      if ltx then UIComponent(ltx):SetStateText(map_label(entry)) end
      local allowed = has_bit(en_mask, entry.bit)
      local sname = map_short_name(entry)
      c:SetTooltipText(allowed
        and tr(
          "Включить карту «" .. sname .. "» в поиск боя",
          "Include " .. sname .. " in matchmaking",
          "Incluir «" .. sname .. "» en la búsqueda de batalla"
        )
        or tr(
          "Отключена администратором сервера",
          "Disabled by server admin",
          "Desactivado por el administrador del servidor"
        ))
    end
  end
end

local function apply_mask_to_submenu_checks()
  if not twa_map_chks then return end
  local en_mask = twa_enabled_mask or ALL_MASK
  local sel = mask_and(twa_selected_mask or ALL_MASK, en_mask)
  if sel == 0 then sel = en_mask end
  for _, entry in ipairs(CANONICAL_MAPS) do
    local c = twa_map_chks[entry.bit]
    if c then
      local allowed = has_bit(en_mask, entry.bit)
      local on = allowed and has_bit(sel, entry.bit)
      set_box_checked(c, on, (not allowed) or twa_boxes_locked)
    end
  end
end

local function layout_map_submenu()
  if not twa_map_panel then return end
  local vis = (twa_map_panel_open == true) and (twa_boxes_locked ~= true)
  twa_map_panel:SetVisible(vis)
  twa_btn_all:SetVisible(vis)
  twa_btn_hidden:SetVisible(vis)
  twa_btn_close:SetVisible(vis)
  if not vis then
    for _, c in pairs(twa_map_chks) do c:SetVisible(false) end
    return
  end

  local play_x = x_of("play_button")
  local right_x = x_of("top_frame_right")
  local px = play_x + 90
  if px + PANEL_W > right_x + 360 then
    px = math.max(16, right_x + 360 - PANEL_W)
  end
  local py = 84

  twa_map_panel:PropagatePriority(260)
  twa_map_panel:MoveTo(px, py)
  twa_btn_all:PropagatePriority(270)
  twa_btn_all:MoveTo(px + 14, py + 14)
  twa_btn_hidden:PropagatePriority(270)
  twa_btn_hidden:MoveTo(px + 140, py + 14)
  twa_btn_close:PropagatePriority(270)
  twa_btn_close:MoveTo(px + 290, py + 14)

  local en_mask = twa_enabled_mask or ALL_MASK
  for idx, entry in ipairs(CANONICAL_MAPS) do
    local c = twa_map_chks[entry.bit]
    if c then
      local col = (idx - 1) % 2
      local row = math.floor((idx - 1) / 2)
      local allowed = has_bit(en_mask, entry.bit)
      c:PropagatePriority(270)
      c:MoveTo(px + 14 + col * 202, py + 54 + row * 37)
      c:SetInteractive(allowed and not twa_boxes_locked)
      c:SetDisabled((not allowed) or twa_boxes_locked)
      c:SetVisible(true)
    end
  end
end

local function set_submenu_open(open_flag)
  ensure_map_submenu()
  twa_map_panel_open = open_flag and (not twa_boxes_locked) or false
  if twa_map_panel_open then
    apply_mask_to_submenu_checks()
  end
  layout_map_submenu()
  pcall(map_button)
end

-- Serialization & Server Sync (`{"modes":[...],"mask":"ffff"}` <= 60 bytes!)
local function prefs_json(has_mode, mask_val)
  local list = {}
  for _, mode in ipairs(MODES) do
    if has_mode(mode[1]) then list[#list + 1] = '"' .. mode[1] .. '"' end
  end
  return '{"modes":[' .. table.concat(list, ",") .. '],"mask":"' .. fmt_hex_mask(mask_val) .. '"}', #list
end

local function queued()
  local sp = m_root:Find("status_parent")
  if not sp then return false end
  local _, y = UIComponent(sp):Position()
  return y >= 0
end

local function lock_controls()
  local locked = (queued() == true)
  if locked == twa_boxes_locked then return end
  twa_boxes_locked = locked
  if locked and twa_map_panel_open then
    twa_map_panel_open = false
    pcall(layout_map_submenu)
  end
  if twa_boxes then
    for _, box in pairs(twa_boxes) do
      set_box_checked(box, ticked(box), locked)
    end
  end
  if twa_map_btn then
    twa_map_btn:SetState(locked and "inactive" or "active")
    twa_map_btn:SetDisabled(locked)
    pcall(map_button)
  end
end

TWA_SEND_TICKS = 6

local function mark_user_edit()
  local now_t = os and os.clock and os.clock() or 0
  if now_t > 0 then
    twa_user_edit_until = now_t + 3.0
  end
end

local function send_current_prefs()
  if not twa_boxes then return end
  local wanted, n = prefs_json(function(mode) return ticked(twa_boxes[mode]) end, twa_selected_mask or ALL_MASK)
  if n == 0 then return end
  mark_user_edit()
  twa_modes_sent, twa_modes_wait = wanted, TWA_SEND_TICKS
  twa_queue_modes(wanted)
end

local function show_prefs(boxes, reply)
  local locked = (twa_boxes_locked == true)
  for mode, box in pairs(boxes) do
    local on = reply:find('"' .. mode .. '"') ~= nil
    set_box_checked(box, on, locked)
  end
  local hex_m = reply:match('"mask":"([0-9a-fA-F]+)"')
  if hex_m then
    twa_selected_mask = parse_hex_mask(hex_m, ALL_MASK)
  elseif not twa_selected_mask then
    twa_selected_mask = ALL_MASK
  end
  apply_mask_to_submenu_checks()
  pcall(map_button)
end

local function read_submenu_mask()
  if not (twa_map_panel_open and twa_map_chks) then return twa_selected_mask or ALL_MASK, false end
  local en_mask = twa_enabled_mask or ALL_MASK
  local m = 0
  for _, entry in ipairs(CANONICAL_MAPS) do
    local c = twa_map_chks[entry.bit]
    if c and has_bit(en_mask, entry.bit) and ticked(c) then
      m = m + POW2[entry.bit + 1]
    end
  end
  if m == 0 then
    apply_mask_to_submenu_checks()
    return twa_selected_mask or en_mask, false
  end
  if m ~= (twa_selected_mask or ALL_MASK) then
    twa_selected_mask = m
    pcall(map_button)
    return m, true
  end
  return m, false
end

local function sync_prefs()
  local boxes = checkboxes()
  pcall(map_button)
  local reply = twa_modes and twa_modes() or ""
  if reply == "" then return end

  local srv_mask = parse_hex_mask(reply:match('"mask":"([0-9a-fA-F]+)"'), ALL_MASK)
  local server = prefs_json(function(mode) return reply:find('"' .. mode .. '"') ~= nil end, srv_mask)

  local cur_mask, map_changed = read_submenu_mask()
  if map_changed then
    send_current_prefs()
    return
  end

  if twa_modes_sent then
    twa_modes_wait = twa_modes_wait - 1
    if twa_modes_sent ~= server and twa_modes_wait > 0 then return end
    twa_modes_sent, twa_modes_shown = nil, nil
  end

  local now_t = os and os.clock and os.clock() or 0
  local editing = (twa_user_edit_until or 0) > now_t and now_t > 0

  local wanted, n = prefs_json(function(mode) return ticked(boxes[mode]) end, twa_selected_mask or srv_mask)
  if (not editing) and (reply ~= twa_modes_shown or n == 0) then
    twa_modes_shown = reply
    show_prefs(boxes, reply)
  elseif wanted ~= server then
    twa_modes_sent, twa_modes_wait = wanted, TWA_SEND_TICKS
    twa_queue_modes(wanted)
  end
end

local function layout_controls(body)
  local list = body:match('"allowed":%[(.-)%]')
  local allowed, n = {}, 0
  for _, mode in ipairs(MODES) do
    if not list or list:find('"' .. mode[1] .. '"') then allowed[mode[1]], n = true, n + 1 end
  end
  if n < 2 then n = 0 end
  local play_x = x_of("play_button")
  local x, y = play_x - TWA_PLAY_GAP - n * TWA_BOX_STEP, TWA_BOX_Y
  if x < TWA_TABS_END then x, y = math.max(x, 0), TWA_BOX_Y_LOW end
  for _, mode in ipairs(MODES) do
    local box = twa_boxes[mode[1]]
    local visible = (n > 0) and (allowed[mode[1]] == true)
    box:SetVisible(visible)
    if visible then
      box:MoveTo(x, y)
      x = x + TWA_BOX_STEP
    end
  end
  if twa_map_btn then
    twa_map_btn:SetVisible(true)
    twa_map_btn:MoveTo(play_x + 186, 48)
  end
  if twa_map_panel_open then
    layout_map_submenu()
  end
end

local function box_texts(body)
  local modes = body:match('"modes":(%b{})') or ""
  for _, mode in ipairs(MODES) do
    local cnt = tonumber(modes:match('"' .. mode[1] .. '":(%d+)'))
    local mname = mode_display(mode)
    local text = cnt and string.format("%s  %d", mname, cnt) or mname
    local ltx = twa_boxes[mode[1]] and twa_boxes[mode[1]]:Find("label_tx")
    if ltx then UIComponent(ltx):SetStateText(text) end
  end
end

local function can_fire_btn(key)
  local now_t = os and os.clock and os.clock() or 0
  local prev = twa_btn_last_fire[key] or 0
  if now_t > 0 and (now_t - prev) < 0.25 then return false end
  twa_btn_last_fire[key] = now_t
  return true
end

local function handle_btn_action(name)
  if twa_boxes_locked then return end
  if name == "twa_map_btn" then
    if not can_fire_btn(name) then return end
    set_submenu_open(not twa_map_panel_open)
    twa_log("map submenu toggled: " .. tostring(twa_map_panel_open))
  elseif name == "twa_btn_all" then
    if not can_fire_btn(name) then return end
    twa_selected_mask = twa_enabled_mask or ALL_MASK
    apply_mask_to_submenu_checks()
    pcall(map_button)
    send_current_prefs()
    twa_log("map filter set: ALL (" .. fmt_hex_mask(twa_selected_mask) .. ")")
  elseif name == "twa_btn_hidden" then
    if not can_fire_btn(name) then return end
    local hm = mask_and(HIDDEN_MASK, twa_enabled_mask or ALL_MASK)
    if hm == 0 then hm = twa_enabled_mask or ALL_MASK end
    twa_selected_mask = hm
    apply_mask_to_submenu_checks()
    pcall(map_button)
    send_current_prefs()
    twa_log("map filter set: HIDDEN (" .. fmt_hex_mask(twa_selected_mask) .. ")")
  elseif name == "twa_btn_close" then
    if not can_fire_btn(name) then return end
    set_submenu_open(false)
    twa_log("map submenu closed")
  end
end

local function poll_button_clicks()
  if twa_boxes_locked then return end
  local btns = {
    {"twa_map_btn", twa_map_btn},
    {"twa_btn_all", twa_btn_all},
    {"twa_btn_hidden", twa_btn_hidden},
    {"twa_btn_close", twa_btn_close},
  }
  for _, item in ipairs(btns) do
    local name, btn = item[1], item[2]
    if btn and btn:Visible() then
      local st = btn:CurrentState() or ""
      if st == "down" then
        twa_btn_down[name] = true
      elseif twa_btn_down[name] then
        twa_btn_down[name] = false
        if st == "hover" or st == "active" then
          handle_btn_action(name)
        end
      end
    else
      twa_btn_down[name] = false
    end
  end
end

function twa_on_component_click(context)
  if not context then return end
  local cname = context.string
  if (not cname or cname == "") and context.component then
    local ok, id = pcall(function() return UIComponent(context.component):Id() end)
    if ok then cname = id end
  end
  if cname == "twa_map_btn" or cname == "twa_btn_all" or cname == "twa_btn_hidden" or cname == "twa_btn_close" then
    pcall(handle_btn_action, cname)
  end
end

local function tick()
  local top_c = m_root and m_root:Find("top_frame")
  if not (top_c and UIComponent(top_c):Find("play_button") and UIComponent(top_c):Find("top_frame_right")) then
    return
  end
  if twa_lang_code == nil or twa_lang_code == "en" then
    local ok, r = pcall(detect_lang)
    if ok and (r == "ru" or r == "es") and r ~= twa_lang_code then
      twa_lang_code = r
      twa_btn_texts = {}
    end
  end
  local body = m_root and twa_status() or ""
  local text, tooltip = queue_text(body)
  if not text then return end
  local en_hex = body:match('"enabled_mask":"([0-9a-fA-F]+)"')
  if en_hex and #en_hex == 4 then
    twa_enabled_mask = parse_hex_mask(en_hex, ALL_MASK)
  end
  local l = label(text)
  l:SetStateText(tostring(text or ""))
  l:SetTooltipText(tostring(tooltip or ""))
  sync_prefs()
  layout_controls(body)
  box_texts(body)
end

function twa_tick()
  local ok, err = pcall(tick)
  if not ok then twa_log("twa_tick: " .. tostring(err)) end
end

local MODE_ROWS = {"pvp_button", "custom_battle_button", "pve_button"}

local function order_mode_rows()
  local panel = m_root and m_root:Find("ftp_battle_mode_select")
  if not panel then return end
  local rows, ys = {}, {}
  for i, name in ipairs(MODE_ROWS) do
    local row = UIComponent(panel):Find(name)
    if not row then return end
    rows[i] = UIComponent(row)
    local _, y = rows[i]:Position()
    ys[i] = y
  end
  table.sort(ys)
  for i, row in ipairs(rows) do
    local x, y = row:Position()
    if y ~= ys[i] then
      row:SetDockingPoint(0, 0)
      row:MoveTo(x, ys[i])
    end
  end
end

function twa_fast_tick()
  local ok, err = pcall(lock_controls)
  if not ok then twa_log("twa_fast_tick: " .. tostring(err)) end
  ok, err = pcall(poll_button_clicks)
  if not ok then twa_log("twa_fast_tick btn: " .. tostring(err)) end
  if twa_map_panel_open then
    local ok2, _, changed = pcall(read_submenu_mask)
    if ok2 and changed then
      pcall(send_current_prefs)
    end
  end
  ok, err = pcall(order_mode_rows)
  if not ok then twa_log("twa_fast_tick rows: " .. tostring(err)) end
end

twa_boxes_locked, twa_modes_shown = false, nil
twa_label, twa_boxes, twa_map_btn, twa_map_panel, twa_map_chks = nil, nil, nil, nil, nil
twa_btn_all, twa_btn_hidden, twa_btn_close = nil, nil, nil
twa_lang_code = nil
twa_map_panel_open = false
twa_btn_down = {}
twa_btn_last_fire = {}
twa_btn_texts = {}
twa_user_edit_until = 0

-- Note: Button clicks are handled cleanly by our 100ms `poll_button_clicks()` loop without
-- hooking `ComponentLClickUp` / `events.ComponentLClickUp`, avoiding any interference with
-- CA's `export_advice.luac` event handlers!

if Timers and Timers.register_repeating then
  if not twa_timer_fast_on then
    function twa_timer_fast() twa_fast_tick() end
    Timers.register_repeating("twa_timer_fast", 100)
    twa_timer_fast_on = true
  end
  if not twa_timer then
    function twa_timer_tick() twa_tick() end
    Timers.register_repeating("twa_timer_tick", 1000)
    twa_timer = true
  end
  twa_log("twa_mod.lua v1.7.5 loaded (RU/EN/ES, strict-typed post-battle safe, high-prio submenu), m_root " .. tostring(m_root))
end
