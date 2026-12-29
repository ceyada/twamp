-- Run by twa_mod.dll in the frontend's Lua env (frontend_scripted.lua's), each time the frontend
-- is built and whenever this file changes. twa_status() is the latest /api/status body (or ""),
-- twa_modes() is the latest /v2/rpc/queue_modes response, twa_queue_modes(json) posts preferences,
-- twa_log(text) writes to twa_mod.log. m_root is the frontend's UI root.

local MAP_LABELS = {
  random              = {ru = "Случайная",        en = "Random"},
  rubicon             = {ru = "Рубикон",          en = "Rubicon"},
  oasis               = {ru = "Оазис",            en = "Oasis"},
  changban            = {ru = "Чанбань",          en = "Changban"},
  vesuvius            = {ru = "Везувий",          en = "Vesuvius"},
  mycale              = {ru = "Микале",           en = "Mycale"},
  salernum            = {ru = "Салернум",         en = "Salernum"},
  alps                = {ru = "Альпы",            en = "Alps"},
  thermopylae         = {ru = "Фермопилы",        en = "Thermopylae"},
  marathon            = {ru = "Марафон",          en = "Marathon"},
  teutoburg_forest    = {ru = "Тевтобург",        en = "Teutoburg"},
  capitoline_hill     = {ru = "Капитолий",        en = "Capitoline"},
  capua               = {ru = "Капуя",            en = "Capua"},
  gergovia            = {ru = "Герговия",         en = "Gergovia"},
  germania            = {ru = "Германия",         en = "Germania"},
  hadrians_wall       = {ru = "Вал Адриана",      en = "Hadrian's Wall"},
  passage_of_augustus = {ru = "Перевал Августа",  en = "Passage of Aug."},
}

local DEFAULT_MAPS = {
  "random", "rubicon", "oasis", "changban", "vesuvius", "mycale",
  "salernum", "alps", "thermopylae", "marathon", "teutoburg_forest",
  "capitoline_hill", "capua", "gergovia", "germania", "hadrians_wall",
  "passage_of_augustus"
}

local function detect_ru()
  if not m_root then return false end
  local top = m_root:Find("top_frame")
  local pb = top and UIComponent(top):Find("play_button")
  if pb then
    local ok, txt = pcall(function() return UIComponent(pb):GetStateText() end)
    if ok and type(txt) == "string" and (txt:find("\208") or txt:find("\209")) then
      return true
    end
  end
  -- Fallback: inspect top menu tab text ("АРМИИ" vs "ARMIES")
  local arm = top and UIComponent(top):Find("armies_tab")
  if arm then
    local ok, txt = pcall(function() return UIComponent(arm):GetStateText() end)
    if ok and type(txt) == "string" and (txt:find("\208") or txt:find("\209")) then
      return true
    end
  end
  return false
end

local function is_ru()
  if twa_lang_ru == nil then
    local ok, res = pcall(detect_ru)
    if ok and res then twa_lang_ru = true else twa_lang_ru = false end
  end
  return twa_lang_ru
end

local function map_label(key)
  local entry = MAP_LABELS[key]
  if entry then return is_ru() and entry.ru or entry.en end
  return tostring(key or "random")
end

local function count(body, pattern)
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
  local territory, annihilation = count(body, '"mode":"territory"'), count(body, '"mode":"annihilation"')
  local modes = body:match('"modes":(%b{})') or ""
  if is_ru() then
    local text = string.format("%d в очереди", players)
    if online then text = string.format("%d онлайн, ", online) .. text end
    local tip = string.format(
      "Боёв идёт: %d\nТерритория (респавн): %d в очереди, %d боёв\nКлассика (1 жизнь): %d в очереди, %d боёв",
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

local function parse_server_maps(body)
  local arr = body:match('"maps":%[(.-)%]')
  if not arr then return DEFAULT_MAPS end
  local out = {}
  for m in arr:gmatch('"([^"]+)"') do
    out[#out + 1] = m
  end
  if #out < 2 then return DEFAULT_MAPS end
  return out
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
  local holder = m_root:CreateComponent(holder_name, template)
  local child = holder and UIComponent(holder):Find(child_name)
  if not (top and child) then error("no " .. child_name .. " in " .. template) end
  UIComponent(top):Adopt(child)
  UIComponent(holder):SetVisible(false)
  return UIComponent(child)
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

-- Battle Mode checkboxes (`Territory` / `Classic`) + clickable Map Selector button (`Map: Random / Oasis / ...`)
TWA_TABS_END, TWA_BOX_STEP, TWA_PLAY_GAP, TWA_BOX_Y, TWA_BOX_Y_LOW = 640, 152, 8, 5, 48
local MODES = {
  {"territory", "Территория", "Territory"},
  {"annihilation", "Классика", "Classic"},
}

local function mode_display(mode_entry)
  return is_ru() and mode_entry[2] or mode_entry[3]
end

local function checkboxes()
  if not twa_boxes then
    twa_boxes = {}
    for _, mode in ipairs(MODES) do
      -- Keep direct child of m_root (full-screen hit-test!) so clicks at y=48+ are never clipped by top_frame!
      local box = m_root:CreateComponent("twa_mode_" .. mode[1], "ui/templates/checkbox")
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
    local lbl = UIComponent(box:Find("label_tx"))
    lbl:Resize(118, 36)
    lbl:SetInteractive(false)
    if mode[1] == "territory" then
      box:SetTooltipText(is_ru()
        and "Режим «Территория» (респавн отрядов и захват точек). Работает в PvP и против ИИ."
        or "Territory mode (unit respawn & capture points). Works in PvP and vs AI.")
    else
      box:SetTooltipText(is_ru()
        and "Режим «Классика» (1 жизнь, захват вражеской базы). Работает в PvP и против ИИ."
        or "Classic mode (1 life, capture enemy base). Works in PvP and vs AI.")
    end
  end
  return twa_boxes
end

local function set_map_button_text(full_txt)
  if not twa_map_btn then return end
  if twa_map_btn_last_txt == full_txt then return end
  local cur_st = twa_map_btn:CurrentState()
  if not cur_st or cur_st == "" or cur_st == "NewState" then cur_st = "active" end
  for _, st in ipairs({"active", "hover", "down", "inactive"}) do
    pcall(function()
      twa_map_btn:SetState(st)
      twa_map_btn:SetStateText(full_txt)
    end)
  end
  twa_map_btn:SetState(twa_boxes_locked and "inactive" or cur_st)
  twa_map_btn_last_txt = full_txt
end

local function map_button()
  if not twa_map_btn then
    -- Direct child of m_root so mouse hit-testing at y=48..80 is NEVER clipped by top_frame's 44px height!
    local btn = m_root:CreateComponent("twa_map_btn", "ui/templates/basic_button")
    if not btn then error("no basic_button template") end
    twa_map_btn = UIComponent(btn)
    twa_map_btn:PropagatePriority(100)
    twa_map_btn:SetInteractive(true)
    twa_map_btn:SetDisabled(false)
    twa_map_btn:SetState("active")
    twa_map_btn_last_txt = nil
    twa_log("twa map selector button created")
  end
  twa_map_btn:SetDockingPoint(0, 0)
  twa_map_btn:Resize(218, 30)
  local prefix = is_ru() and "Карта: " or "Map: "
  local full_txt = prefix .. map_label(twa_selected_map or "random")
  set_map_button_text(full_txt)
  twa_map_btn:SetTooltipText(is_ru()
    and "Нажмите, чтобы переключить карту для боя (16 карт, вкл. Оазис, Чанбань, Везувий, Микале).\nТакже можно выбрать командой в чате: /map <название> или /maps"
    or "Click to cycle your preferred battle map (16 maps, incl. Oasis, Changban, Vesuvius, Mycale).\nYou can also pick via chat: /map <name> or /maps")
  return twa_map_btn
end

local function ticked(box) return box:CurrentState():find("selected") ~= nil end

local function prefs_json(has, map_key)
  local list = {}
  for _, mode in ipairs(MODES) do
    if has(mode[1]) then list[#list + 1] = '"' .. mode[1] .. '"' end
  end
  local mk = tostring(map_key or twa_selected_map or "random")
  return '{"modes":[' .. table.concat(list, ",") .. '],"map":"' .. mk .. '"}', #list
end

local function queued()
  local sp = m_root:Find("status_parent")
  if not sp then return false end
  local _, y = UIComponent(sp):Position()
  return y >= 0
end

local function lock_controls()
  local locked = queued()
  if locked == twa_boxes_locked then return end
  twa_boxes_locked = locked
  if twa_boxes then
    for _, box in pairs(twa_boxes) do
      local on = ticked(box)
      box:SetState(locked and (on and "selected_inactive" or "inactive") or (on and "selected" or "active"))
      box:SetDisabled(locked)
    end
  end
  if twa_map_btn then
    twa_map_btn:SetState(locked and "inactive" or "active")
    twa_map_btn:SetDisabled(locked)
  end
end

TWA_SEND_TICKS = 5

local function show_prefs(boxes, reply)
  local locked = twa_boxes_locked
  for mode, box in pairs(boxes) do
    local on = reply:find('"' .. mode .. '"') ~= nil
    if on ~= ticked(box) then
      box:SetState(locked and (on and "selected_inactive" or "inactive") or (on and "selected" or "active"))
    end
  end
  local m = reply:match('"map":"([^"]+)"')
  if m and m ~= "" then
    twa_selected_map = m
  elseif not twa_selected_map then
    twa_selected_map = "random"
  end
  pcall(map_button)
end

local function send_current_prefs()
  if not twa_boxes then return end
  local wanted, n = prefs_json(function(mode) return ticked(twa_boxes[mode]) end, twa_selected_map)
  if n == 0 then return end
  twa_modes_sent, twa_modes_wait = wanted, TWA_SEND_TICKS
  twa_queue_modes(wanted)
end

local function sync_prefs()
  local boxes = checkboxes()
  pcall(map_button)
  local reply = twa_modes and twa_modes() or ""
  if reply == "" then return end
  local srv_map = reply:match('"map":"([^"]+)"') or "random"
  local server = prefs_json(function(mode) return reply:find('"' .. mode .. '"') ~= nil end, srv_map)
  if twa_modes_sent then
    twa_modes_wait = twa_modes_wait - 1
    if twa_modes_sent ~= server and twa_modes_wait > 0 then return end
    twa_modes_sent, twa_modes_shown = nil, nil
  end
  local wanted, n = prefs_json(function(mode) return ticked(boxes[mode]) end, twa_selected_map or srv_map)
  if reply ~= twa_modes_shown or n == 0 then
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
  local first_x = x
  for _, mode in ipairs(MODES) do
    local box, visible = twa_boxes[mode[1]], n > 0 and allowed[mode[1]] or false
    box:SetVisible(visible)
    if visible then
      box:MoveTo(x, y)
      x = x + TWA_BOX_STEP
    end
  end
  if twa_map_btn then
    twa_map_btn:SetVisible(true)
    -- Place cleanly directly below the Play mode dropdown (`БОЙ ПРОТИВ ИГРОКОВ ▾`) — zero overlap with tabs or missions!
    local map_x = play_x + 186
    local map_y = 48
    twa_map_btn:MoveTo(map_x, map_y)
  end
end

local function box_texts(body)
  local modes = body:match('"modes":(%b{})') or ""
  for _, mode in ipairs(MODES) do
    local cnt = tonumber(modes:match('"' .. mode[1] .. '":(%d+)'))
    local mname = mode_display(mode)
    local text = cnt and string.format("%s  %d", mname, cnt) or mname
    UIComponent(twa_boxes[mode[1]]:Find("label_tx")):SetStateText(text)
  end
end

local function poll_map_button_click()
  if not twa_map_btn or twa_boxes_locked then return end
  local st = twa_map_btn:CurrentState() or ""
  if st == "down" then
    twa_map_btn_was_down = true
  elseif twa_map_btn_was_down then
    twa_map_btn_was_down = false
    if st == "hover" or st == "active" then
      twa_cycle_map()
    end
  end
end

function twa_cycle_map()
  if twa_boxes_locked then return end
  -- Debounce so event callback + state poller can never double-fire on one click
  local now_t = os and os.clock and os.clock() or 0
  if twa_last_map_click and now_t > 0 and (now_t - twa_last_map_click) < 0.25 then return end
  twa_last_map_click = now_t
  local maps = twa_server_maps or DEFAULT_MAPS
  local cur = twa_selected_map or "random"
  local idx = 1
  for i, m in ipairs(maps) do
    if m == cur then idx = i break end
  end
  idx = (idx % #maps) + 1
  twa_selected_map = maps[idx]
  pcall(map_button)
  send_current_prefs()
  twa_log("map switched to: " .. tostring(twa_selected_map))
end

function twa_on_component_click(context)
  if not context then return end
  local cname = context.string
  if (not cname or cname == "") and context.component then
    local ok, id = pcall(function() return UIComponent(context.component):Id() end)
    if ok then cname = id end
  end
  if cname == "twa_map_btn" then
    pcall(twa_cycle_map)
  end
end

local function tick()
  -- Re-check language once play_button text is populated
  if twa_lang_ru == false then
    local ok, r = pcall(detect_ru)
    if ok and r then twa_lang_ru = true end
  end
  local body = m_root and twa_status() or ""
  local text, tooltip = queue_text(body)
  if not text then return end
  twa_server_maps = parse_server_maps(body)
  local l = label(text)
  l:SetStateText(text)
  l:SetTooltipText(tooltip)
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
  ok, err = pcall(poll_map_button_click)
  if not ok then twa_log("twa_fast_tick mapclick: " .. tostring(err)) end
  ok, err = pcall(order_mode_rows)
  if not ok then twa_log("twa_fast_tick rows: " .. tostring(err)) end
end

twa_boxes_locked, twa_modes_shown = nil, nil
twa_lang_ru = nil
twa_map_btn_was_down = false

if not twa_click_registered then
  local handler = function(ctx) twa_on_component_click(ctx) end
  if AddEventCallBack then
    pcall(AddEventCallBack, "ComponentLClickUp", handler)
  end
  if events and events.ComponentLClickUp then
    table.insert(events.ComponentLClickUp, handler)
  end
  twa_click_registered = true
end

if Timers and Timers.register_repeating then
  if not twa_timer then
    function twa_timer_tick() twa_tick() end
    Timers.register_repeating("twa_timer_tick", 1000)
    twa_timer = true
  end
  if not twa_timer_fast_on then
    function twa_timer_fast() twa_fast_tick() end
    Timers.register_repeating("twa_timer_fast", 100)
    twa_timer_fast_on = true
  end
  twa_log("twa_mod.lua v1.5 loaded, m_root " .. tostring(m_root))
end
