-- Run by twa_mod.dll in the frontend's Lua env (frontend_scripted.lua's), each time the frontend
-- is built and whenever this file changes. twa_status() is the latest /api/status body (or ""),
-- twa_log(text) writes to twa_mod.log. m_root is the frontend's UI root, set by
-- frontend_scripted.lua on UICreated.

local function count(body, pattern)
  local n = 0
  for _ in body:gmatch(pattern) do n = n + 1 end
  return n
end

-- ("8 online, 2 queued", tooltip with the battles and the split by mode), or nil before the
-- first answer. Short, to fit the bar beside the Play dropdown.
local function queued_in(modes, mode)
  return tonumber(modes:match('"' .. mode .. '":(%d+)')) or 0
end

local function queue_text(body)
  local queue = body:match('"queue":(%b{})')
  local players = queue and tonumber(queue:match('"players":(%d+)'))
  if not players then return nil end
  local online = tonumber(body:match('"online":(%d+)'))
  local territory, annihilation = count(body, '"mode":"territory"'), count(body, '"mode":"annihilation"')
  local text = string.format("%d queued", players)
  if online then text = string.format("%d online, ", online) .. text end
  local modes = body:match('"modes":(%b{})') or ""
  -- A player queued for both modes counts in both.
  return text, string.format("Battles: %d\nTerritory: %d in queue, %d battles\nAnnihilation: %d in queue, %d battles",
    territory + annihilation, queued_in(modes, "territory"), territory, queued_in(modes, "annihilation"), annihilation)
end

-- Positions are screen pixels. The game docks its own top bar per resolution: the tabs to the
-- left edge (they end at 526), the Play button near the middle and the currencies
-- (top_frame_right) to the right edge. So ours follow those components, read every tick.
local function x_of(name)
  local top = m_root:Find("top_frame")
  local c = top and UIComponent(top):Find(name)
  if not c then error("no " .. name) end
  return (UIComponent(c):Position())
end

-- A text: stat_grouping_panel's group_value (Hypatia 14pt light grey, ~8 px a character), in the
-- top bar between the Play dropdown (ends 371 right of play_button) and the currencies, or under
-- the currencies when that gap is too narrow; the rest of the template stays hidden.
TWA_DROPDOWN_END, TWA_CHAR_PX = 371, 8
-- A child of a new copy of `template`, moved under the top bar. Errors (caught by twa_tick's
-- pcall) rather than handing Adopt a missing component, which crashes the game (0x108d8511).
local function adopt_from(template, holder_name, child_name)
  local top = m_root:Find("top_frame")
  local holder = m_root:CreateComponent(holder_name, template)
  local child = holder and UIComponent(holder):Find(child_name)
  if not (top and child) then error("no " .. child_name .. " in " .. template) end
  UIComponent(top):Adopt(child)
  UIComponent(holder):SetVisible(false)
  return UIComponent(child)
end

-- Made once per frontend and kept across reloads of this file (a reload only re-lays it out).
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
    twa_label:MoveTo(right + 10, 58) -- below the 55-high premium button
  end
  twa_label:SetOpacity(255) -- the label comes in faint
  twa_label:SetInteractive(true) -- a text component takes no hover, so shows no tooltip, otherwise
  return twa_label
end

-- The game modes the player queues for (Nakama queue_modes), as checkboxes in the top bar right
-- before the Play button, or on the row below when the tabs leave no room.
-- A slot is 160: "Annihilation  0" with its tick box is ~145 wide. The last box ends a gap
-- before Play, so a click on Play's edge can't land on it.
TWA_TABS_END, TWA_BOX_STEP, TWA_PLAY_GAP, TWA_BOX_Y, TWA_BOX_Y_LOW = 526, 160, 10, 4, 44
-- A checkbox's state is "selected" when ticked; the game toggles it on click.
local MODES = {{"territory", "Territory"}, {"annihilation", "Annihilation"}}

local function checkboxes()
  if not twa_boxes then
    twa_boxes = {}
    for _, mode in ipairs(MODES) do
      -- The template's component is the checkbox itself (states active / selected, label_tx).
      local box = m_root:CreateComponent("twa_mode_" .. mode[1], "ui/templates/checkbox")
      local top = m_root:Find("top_frame")
      if not (box and top) then twa_boxes = nil error("no checkbox template") end
      UIComponent(top):Adopt(box)
      twa_boxes[mode[1]] = UIComponent(box)
    end
  end
  for _, mode in ipairs(MODES) do
    local box = twa_boxes[mode[1]]
    box:SetDockingPoint(0, 0) -- undocked: the template docks to its parent, which overrides MoveTo
    -- The template is 288 wide (label 265): narrow it so it stays clear of the Play button.
    box:Resize(150, 38)
    UIComponent(box:Find("label_tx")):Resize(120, 38)
    UIComponent(box:Find("label_tx")):SetInteractive(false) -- only the tick square takes clicks
    box:SetTooltipText("Play " .. mode[2] .. " battles, vs humans and vs AI")
  end
  return twa_boxes
end

local function ticked(box) return box:CurrentState():find("selected") ~= nil end

-- '{"modes":["territory",...]}' for the modes has(mode) is true for, and how many.
local function modes_json(has)
  local list = {}
  for _, mode in ipairs(MODES) do
    if has(mode[1]) then list[#list + 1] = '"' .. mode[1] .. '"' end
  end
  return '{"modes":[' .. table.concat(list, ",") .. ']}', #list
end

-- Whether the player is queued: the game's matchmaking status (status_parent) sits above the
-- screen (y -55) until then and slides down while queued.
local function queued()
  local _, y = UIComponent(m_root:Find("status_parent")):Position()
  return y >= 0
end

-- Locks the boxes while queued (a ticket keeps the modes it was queued with: Nakama reads them
-- at /v8/matchmake), with the template's greyed states, which also ignore clicks.
local function lock_boxes()
  if not twa_boxes then return end
  local locked = queued()
  if locked == twa_boxes_locked then return end
  twa_boxes_locked = locked
  for _, box in pairs(twa_boxes) do
    local on = ticked(box)
    box:SetState(locked and (on and "selected_inactive" or "inactive") or (on and "selected" or "active"))
    box:SetDisabled(locked)
  end
end

-- Shows the server's modes in the boxes when they arrive, and sends the boxes' when the player
-- changes one, queued or not (Nakama moves a waiting ticket to the new modes). While a change
-- is on its way the boxes keep showing it: the server's older answer would tick an unticked box
-- back. Unticking both puts the server's back.
TWA_SEND_TICKS = 5 -- ticks to wait for the answer before showing the server's modes again

local function show_modes(boxes, reply)
  local locked = twa_boxes_locked
  for mode, box in pairs(boxes) do
    local on = reply:find('"' .. mode .. '"') ~= nil
    if on ~= ticked(box) then
      box:SetState(locked and (on and "selected_inactive" or "inactive") or (on and "selected" or "active"))
    end
  end
end

local function sync_modes()
  local boxes = checkboxes()
  local reply = twa_modes and twa_modes() or ""
  if reply == "" then return end
  local server = modes_json(function(mode) return reply:find('"' .. mode .. '"') ~= nil end)
  if twa_modes_sent then
    twa_modes_wait = twa_modes_wait - 1
    if twa_modes_sent ~= server and twa_modes_wait > 0 then return end
    twa_modes_sent, twa_modes_shown = nil, nil -- answered, or given up on: the server's state
  end
  local wanted, n = modes_json(function(mode) return ticked(boxes[mode]) end)
  if reply ~= twa_modes_shown or n == 0 then
    twa_modes_shown = reply
    show_modes(boxes, reply)
  elseif wanted ~= server then
    twa_modes_sent, twa_modes_wait = wanted, TWA_SEND_TICKS
    twa_queue_modes(wanted)
  end
end

-- Shows the boxes of the modes the server's policy allows (status queue.allowed; every mode
-- from a server that doesn't say), side by side; none when only one is allowed.
local function layout_boxes(body)
  local list = body:match('"allowed":%[(.-)%]')
  local allowed, n = {}, 0
  for _, mode in ipairs(MODES) do
    if not list or list:find('"' .. mode[1] .. '"') then allowed[mode[1]], n = true, n + 1 end
  end
  if n < 2 then n = 0 end
  -- The play_button component starts where its art does (869 at 1920 wide).
  local x, y = x_of("play_button") - TWA_PLAY_GAP - n * TWA_BOX_STEP, TWA_BOX_Y
  if x < TWA_TABS_END then x, y = math.max(x, 0), TWA_BOX_Y_LOW end
  for _, mode in ipairs(MODES) do
    local box, visible = twa_boxes[mode[1]], n > 0 and allowed[mode[1]] or false
    box:SetVisible(visible)
    if visible then
      box:MoveTo(x, y)
      x = x + TWA_BOX_STEP
    end
  end
end

-- Each box's label with that mode's queued players: "Territory  2".
local function box_texts(body)
  local modes = body:match('"modes":(%b{})') or ""
  for _, mode in ipairs(MODES) do
    local count = tonumber(modes:match('"' .. mode[1] .. '":(%d+)'))
    local text = count and string.format("%s  %d", mode[2], count) or mode[2]
    UIComponent(twa_boxes[mode[1]]:Find("label_tx")):SetStateText(text)
  end
end

local function tick()
  local body = m_root and twa_status() or ""
  local text, tooltip = queue_text(body)
  if not text then return end
  local l = label(text)
  l:SetStateText(text)
  l:SetTooltipText(tooltip)
  sync_modes()
  layout_boxes(body)
  box_texts(body)
end

function twa_tick()
  local ok, err = pcall(tick)
  if not ok then twa_log("twa_tick: " .. tostring(err)) end
end

-- The Play dropdown (ftp_battle_mode_select) lists vs AI, vs humans, private lobby as fixed rows
-- (docs/protocol "Play mode dropdown"); this shows vs humans first and vs AI last. The rows keep
-- their own places in the panel, dealt out again in our order, so a second pass changes nothing.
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
      row:SetDockingPoint(0, 0) -- undocked, or the panel's docking overrides MoveTo
      row:MoveTo(x, ys[i])
    end
  end
end


-- Every 100 ms: the lock follows the queue at once, and an opened Play dropdown is reordered
-- before it is seen for long.
function twa_fast_tick()
  local ok, err = pcall(lock_boxes)
  if not ok then twa_log("twa_fast_tick: " .. tostring(err)) end
  ok, err = pcall(order_mode_rows)
  if not ok then twa_log("twa_fast_tick rows: " .. tostring(err)) end
end

twa_boxes_locked, twa_modes_shown = nil, nil -- re-applied on the next tick; a send in flight stays

-- Timers keeps the function it was given, so it gets one that calls the current twa_tick
-- (a reload replaces twa_tick).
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
  twa_log("twa_mod.lua loaded, m_root " .. tostring(m_root))
end

