-- asus_edit.lua
-- Editing inside the composition, as in ASUS Smart Input / Microsoft Bopomofo.
--
--   Home / End     jump to the start / back to the end
--   Left / Right   move a cursor one character at a time (a number or an
--                  English word is one step); the bubble shows the text
--                  around the cursor and the reading of the next character
--   Shift+BackSpace  forgets what asus_learn.lua learned for the word just
--                  left of the cursor (no cursor: the last word of the
--                  input) and converts it again without that learning; the
--                  cursor and the rest of the text stay. Nothing learned
--                  there: the key is swallowed and nothing changes (a Shift
--                  held a moment too long must not delete text or reach the
--                  app). Outside a composition it goes to the app.
--   Down           candidates for the words starting at the cursor; picking
--                  one (1-9, Space, Enter) replaces only that part, the text
--                  after it stays, and the list moves on to the next
--                  character; Left / Right move it without picking, the
--                  first row keeps the rest as it is (Enter there commits
--                  the sentence, Space only closes the list), Esc closes
--   BackSpace      deletes the character before the cursor
--   typing         inserts at the cursor
--   Esc            leaves the cursor (back to the end of the input)
--
-- While the cursor is in use, the composition is a list of units (one per
-- character / number / English word) with their keys and current text, kept
-- in the context property "asus_edit" (shared with the filter). The text
-- before the cursor is locked by selecting a "fixed" candidate for it; every
-- later segment shows its units' current text as its first candidate (type
-- "edit"), so nothing after the cursor changes unless the user changes it.
-- Down asks asus_lang.lua (property asus_edit_span) to make one segment from
-- the cursor to the end, so its menu lists the words starting there.
--
--   processor  lua_processor@*asus_edit*processor  (before asus_keys)
--   filter     lua_filter@*asus_edit*filter        (before asus_compact)

local kAccepted, kNoop = 1, 2
local XK_Left, XK_Right, XK_Down = 0xff51, 0xff53, 0xff54
local XK_Home, XK_End = 0xff50, 0xff57
local XK_BackSpace, XK_Delete, XK_Escape, XK_space = 0xff08, 0xffff, 0xff1b, 0x20
local XK_Return, XK_KP_Enter = 0xff0d, 0xff8d

local EXPANDED = "_asus_expanded"
local STATE, FIX, SPAN, OPEN_END = "asus_edit", "asus_edit_fix", "asus_edit_span", "asus_edit_unit_end"
local US, FS = "\30", "\31"  -- separators in the serialised state

local zy = require("asus_zhuyin_data")
local shared = require("asus_shared")

local KEYS = "1qaz2wsxedcrfv5tgbyhnujm8ik,9ol.0p;/-"
local SYMBOLS = {
  "ㄅ", "ㄆ", "ㄇ", "ㄈ", "ㄉ", "ㄊ", "ㄋ", "ㄌ", "ㄍ", "ㄎ", "ㄏ", "ㄐ", "ㄑ", "ㄒ",
  "ㄓ", "ㄔ", "ㄕ", "ㄖ", "ㄗ", "ㄘ", "ㄙ", "ㄧ", "ㄨ", "ㄩ", "ㄚ", "ㄛ", "ㄜ", "ㄝ",
  "ㄞ", "ㄟ", "ㄠ", "ㄡ", "ㄢ", "ㄣ", "ㄤ", "ㄥ", "ㄦ",
}
local TONES = { [" "] = "ˉ", ["6"] = "ˊ", ["3"] = "ˇ", ["4"] = "ˋ", ["7"] = "˙" }
local ZHUYIN = {}
for i = 1, #KEYS do ZHUYIN[KEYS:sub(i, i)] = SYMBOLS[i] end

-- Zhuyin for keys (digit keys inside a syllable are Zhuyin, a final tone key
-- is a tone mark).
local function reading(keys)
  local out = {}
  for i = 1, #keys do
    local k = keys:sub(i, i)
    out[#out + 1] = (i == #keys and i > 1 and TONES[k]) or ZHUYIN[k] or k
  end
  return table.concat(out)
end

local function chars(s)
  local out = {}
  for _, cp in utf8.codes(s) do out[#out + 1] = utf8.char(cp) end
  return out
end

local function syllables(keys)
  return require("asus_learn").syllables(keys)
end

local function segments(ctx)
  local ok, segs = pcall(function() return ctx.composition:toSegmentation():get_segments() end)
  return ok and segs or {}
end

-- State --------------------------------------------------------------------
-- { input=, caret= (unit index the cursor is before; #units+1 = end),
--   units = { {s=, e=, text=, kind=} }, ins = {s=, e=} or nil }
local function load(ctx)
  local v = ctx:get_property(STATE)
  if v == nil or v == "" then return nil end
  local parts = {}
  for p in (v .. US):gmatch("(.-)" .. US) do parts[#parts + 1] = p end
  local st = { input = parts[1], caret = tonumber(parts[2]), units = {} }
  local is, ie = parts[3]:match("^(%d+),(%d+)$")
  if is then st.ins = { s = tonumber(is), e = tonumber(ie) } end
  for i = 4, #parts do
    local s, e, kind, text = parts[i]:match("^(%d+)" .. FS .. "(%d+)" .. FS .. "(%a*)" .. FS .. "(.*)$")
    if s then st.units[#st.units + 1] = { s = tonumber(s), e = tonumber(e), kind = kind, text = text } end
  end
  if st.input ~= ctx.input then return nil end
  return st
end

local function save(ctx, st)
  if not st then ctx:set_property(STATE, ""); return end
  local parts = { st.input, tostring(st.caret), st.ins and (st.ins.s .. "," .. st.ins.e) or "" }
  for _, u in ipairs(st.units) do
    parts[#parts + 1] = table.concat({ u.s, u.e, u.kind, u.text }, FS)
  end
  ctx:set_property(STATE, table.concat(parts, US))
end

-- Units from what the composition shows now.
local function units_of(ctx)
  local input, out = ctx.input, {}
  for _, seg in ipairs(segments(ctx)) do
    if seg._end > seg.start then
      local cand = seg:get_selected_candidate()
      local text = cand and cand.text or ""
      local keys = input:sub(seg.start + 1, seg._end)
      local kind = seg:has_tag("asus_num") and "num" or seg:has_tag("asus_en") and "en"
          or seg:has_tag("asus_stray") and "stray" or "zh"
      local syl, starts = nil, nil
      if kind == "zh" then syl, starts = syllables(keys) end
      local cs = chars(text)
      if syl and #syl == #cs then
        for i, ch in ipairs(cs) do
          out[#out + 1] = { s = seg.start + starts[i], e = seg.start + starts[i + 1], text = ch, kind = "zh" }
        end
      else
        out[#out + 1] = { s = seg.start, e = seg._end, text = text, kind = kind }
      end
    end
  end
  return out
end

local function text_between(st, a, b)
  local out = {}
  for _, u in ipairs(st.units) do
    if u.s >= a and u.e <= b then out[#out + 1] = u.text end
  end
  return table.concat(out)
end

-- Key offset where the cursor is.
local function caret_offset(st)
  local u = st.units[st.caret]
  return u and u.s or #st.input
end

-- Composition control --------------------------------------------------------
local function set_list(ctx, expanded)
  require("asus_list").clear(ctx)  -- another list: no row of it is marked
  ctx:set_option(EXPANDED, expanded)
  ctx:set_option("_linear", false)  -- a vertical list, see asus_keys.lua
  ctx:set_option("_auto_commit", false)
end

-- End of the selected segments counted from the start, and whether one of
-- them reaches past `limit`.
local function locked_end(ctx, limit)
  local e = 0
  for _, s in ipairs(segments(ctx)) do
    if s.status ~= "kSelected" and s.status ~= "kConfirmed" then break end
    if s._end > limit then return e, true end
    e = s._end
  end
  return e, false
end

-- Run fn while temporarily mutating ctx.input / selections: keeps asus_edit
-- state and asus_learn picks intact, and tags intermediate segments with
-- asus_edit_fix (dummy sentinel when no fixed candidate is needed) so
-- script_translator does not re-decode the whole sentence on intermediate steps.
local function with_busy(ctx, fn)
  local st = shared.session(ctx)
  local learn = require("asus_learn")
  local prev = st and st.edit_busy or false
  if st then st.edit_busy = true end
  learn.hold(true, ctx)
  local ok, res = pcall(fn)
  learn.hold(false, ctx)
  if st then st.edit_busy = prev end
  if not ok and log then log.error("asus_edit.lua: " .. tostring(res)) end
  return ok, res
end

-- Select one "fixed" candidate with `text` for keys [s, e).
-- While FIX is set, asus_lang*segmentor emits an asus_edit_fix segment (no
-- "abc" tag), so script_translator does not run and Candidate("fixed") is
-- immediately at index 0.
local function select_fixed(ctx, s, e, text)
  local done = false
  with_busy(ctx, function()
    ctx:set_property(SPAN, tostring(s))
    ctx:set_property(FIX, s .. FS .. e .. FS .. text)
    local was = ctx:get_option(EXPANDED)
    ctx:set_option("_auto_commit", false)
    ctx:refresh_non_confirmed_composition()
    local seg = ctx.composition:back()
    if seg and seg.start == s then
      for i = 0, 16 do
        local c = seg:get_candidate_at(i)
        if not c then break end
        -- (Matched by span and text: a later uniquifier may re-wrap it.)
        if c.start == s and c._end == e and c.text == text then ctx:select(i); done = true; break end
      end
    end
    ctx:set_property(FIX, "")
    ctx:set_property(SPAN, "")
    ctx:set_option(EXPANDED, was)
  end)
  return done
end

-- Lock the text before `p` (selected), nothing after it.
local function lock_to(ctx, st, p, skip_refresh)
  local e, past = locked_end(ctx, p)
  if past then
    -- Shortening the input drops the selections that reach past p.
    -- Use the FIX sentinel so intermediate input changes do not invoke
    -- script_translator on the whole sentence.
    local input = ctx.input
    with_busy(ctx, function()
      ctx:set_property(FIX, "0" .. FS .. "0" .. FS)
      ctx.input = input:sub(1, p)
      ctx.input = input
      ctx:set_property(FIX, "")
    end)
    e = locked_end(ctx, p)
  end
  if e < p then select_fixed(ctx, e, p, text_between(st, e, p)) end
  if not skip_refresh then ctx:refresh_non_confirmed_composition() end
end

local function apply(ctx, st)
  save(ctx, st)
  lock_to(ctx, st, st.ins and st.ins.s or caret_offset(st))
end

-- Drop all selections and replace ctx.input with st.input in one step (avoids
-- running 3 wasted conversions on the old input before changing it).
local function replace_input_and_apply(ctx, st)
  save(ctx, st)
  with_busy(ctx, function()
    ctx:set_property(FIX, "0" .. FS .. "0" .. FS)
    ctx.input = ""
    ctx.input = st.input
    ctx:set_property(FIX, "")
  end)
  lock_to(ctx, st, st.ins and st.ins.s or caret_offset(st))
end

-- Text the inserted keys converted to (recorded by the filter), as units.
local function finish_insert(ctx, st)
  if not st.ins then return end
  local conv = ctx:get_property("asus_edit_conv") or ""
  local keys = st.input:sub(st.ins.s + 1, st.ins.e)
  local syl, starts = syllables(keys)
  local cs = chars(conv)
  local new = {}
  if syl and #syl == #cs then
    for i, ch in ipairs(cs) do
      new[#new + 1] = { s = st.ins.s + starts[i], e = st.ins.s + starts[i + 1], text = ch, kind = "zh" }
    end
  else
    new[1] = { s = st.ins.s, e = st.ins.e, text = conv ~= "" and conv or reading(keys), kind = "zh" }
  end
  for i = #new, 1, -1 do table.insert(st.units, st.caret, new[i]) end
  st.caret = st.caret + #new
  st.ins = nil
end

local function shift_units(st, from, delta)
  for _, u in ipairs(st.units) do
    if u.s >= from then u.s, u.e = u.s + delta, u.e + delta end
  end
end

local function leave(ctx)
  save(ctx, nil)
  ctx:set_property("asus_edit_auto", "")
  ctx:set_property(SPAN, "")
  ctx:set_property(OPEN_END, "")
end

-- Processor --------------------------------------------------------------------
local processor = {}

function processor.init(env)
  shared.retain(env)
  local ctx = env.engine.context
  env.conn = ctx.commit_notifier:connect(function(c) leave(c) end)
  -- A composition can also end without a commit (Esc, cleared when the
  -- focus moves); a stale state would keep the other filters waiting.
  env.update_conn = ctx.update_notifier:connect(function(c)
    local ss = shared.session(c)
    if (not ss or not ss.edit_busy) and c.input == "" and (c:get_property(STATE) or "") ~= "" then leave(c) end
  end)
end

function processor.fini(env)
  if env.conn then env.conn:disconnect() end
  if env.update_conn then env.update_conn:disconnect() end
  shared.release(env)
end

local function is_key_char(code, st)
  if code == XK_space then
    -- Space is the first tone of the syllable being inserted (ㄔ + Space:
    -- 吃); with nothing inserted, or after a tone key, it is not a key here.
    return st ~= nil and st.ins ~= nil and TONES[st.input:sub(st.ins.e, st.ins.e)] == nil
  end
  if code < 0x21 or code > 0x7e then return false end
  local ch = string.char(code)
  return ZHUYIN[ch] ~= nil or TONES[ch] ~= nil or ch:match("%a") ~= nil
end

-- Words of the language model's sentence behind cand. Filters wrap it in
-- several ShadowCandidates and get_genuine() removes one layer at a time.
local function sentence_entries(cand)
  local c = cand
  for _ = 1, 8 do
    local ok, sen = pcall(function() return c:to_sentence() end)
    if ok and sen then return sen.entrys end
    local ok2, g = pcall(function() return c:get_genuine() end)
    if not (ok2 and g) then return nil end
    c = g
  end
  return nil
end

-- Index of the unit where the last word starts: the language model's last
-- word for Chinese (the entries of its sentence), the last unit for a number
-- or an English word.
local function last_word_start(ctx, units)
  if #units == 0 then return nil end
  local seg = ctx.composition:back()
  if not seg or seg._end ~= #ctx.input then return nil end
  local first = nil  -- first unit of the last segment
  for i, u in ipairs(units) do
    if u.s >= seg.start then first = i; break end
  end
  if not first then return nil end
  if units[#units].kind ~= "zh" or units[#units].s == seg.start then return math.max(first, #units) end
  local cand = seg:get_selected_candidate()
  local entries = cand and sentence_entries(cand)
  if not (entries and #entries > 0) then return first end
  local n = utf8.len(entries[#entries].text) or 1
  return math.max(first, #units - n + 1)
end

local function open_list(ctx, st)
  finish_insert(ctx, st)
  local u = st.units[st.caret]
  if not u then return false end
  save(ctx, st)
  lock_to(ctx, st, u.s)
  ctx:set_property(OPEN_END, (u.kind == "num" or u.kind == "en") and (u.e .. FS .. u.kind) or "")
  ctx:set_property(SPAN, tostring(u.s))
  set_list(ctx, true)
  ctx:refresh_non_confirmed_composition()
  return true
end

local function close_list(ctx)
  ctx:set_property(SPAN, "")
  ctx:set_property(OPEN_END, "")
  set_list(ctx, false)
  ctx:refresh_non_confirmed_composition()
end

-- A candidate was picked from the list opened at the cursor.
local function picked(ctx, st, index)
  local seg = ctx.composition:back()
  local cand = seg and seg:get_candidate_at(index)
  if not cand then return end
  if cand.type == "edit" then close_list(ctx); return end  -- kept as it was
  local p, q = cand.start, cand._end
  ctx:set_option("_auto_commit", false)
  ctx:select(index)
  ctx:set_property(SPAN, "")
  ctx:set_property(OPEN_END, "")
  -- Replace the units in [p, q) by the picked text.
  local keep, first = {}, nil
  for _, u in ipairs(st.units) do
    if u.e <= p or u.s >= q then keep[#keep + 1] = u
    elseif not first then first = #keep + 1 end
  end
  local keys = st.input:sub(p + 1, q)
  local syl, starts = syllables(keys)
  local cs = chars(cand.text)
  local new = {}
  if syl and #syl == #cs then
    for i, ch in ipairs(cs) do
      new[#new + 1] = { s = p + starts[i], e = p + starts[i + 1], text = ch, kind = "zh" }
    end
  else
    new[1] = { s = p, e = q, text = cand.text, kind = cand.type == "number" and "num"
               or cand.type == "english" and "en" or "zh" }
  end
  first = first or (#keep + 1)
  for i = #new, 1, -1 do table.insert(keep, first, new[i]) end
  st.units = keep
  st.caret = first + #new
  -- (A pick is kept: Esc no longer puts back what Down at the end found.)
  ctx:set_property("asus_edit_auto", "")
  -- On to the next character, as in ASUS Smart Input: its list opens at
  -- once. After the last one the list closes; Enter then commits.
  while st.caret <= #st.units and st.units[st.caret].text == "" do st.caret = st.caret + 1 end
  if st.caret <= #st.units and open_list(ctx, st) then return end
  set_list(ctx, false)
  leave(ctx)
  ctx:refresh_non_confirmed_composition()
end

-- Left / Right in the list at the cursor: the list of the character before /
-- after it, nothing picked. Right after the last one ends the editing.
local function step_list(ctx, st, step)
  local caret = st.caret
  repeat caret = caret + step until caret < 1 or caret > #st.units or st.units[caret].text ~= ""
  if caret < 1 then return end
  ctx:set_property("asus_edit_auto", "")
  ctx:set_property(SPAN, "")
  ctx:set_property(OPEN_END, "")
  if caret > #st.units then
    set_list(ctx, false)
    lock_to(ctx, st, #st.input)
    leave(ctx)
    return
  end
  st.caret = caret
  open_list(ctx, st)
end

-- Shift+BackSpace: forget what was learned for the word left of the cursor.
-- The word: the two characters just left of the cursor (most words have
-- two; a name corrected in one character, 自豪 -> 志豪, is a word to the
-- user but to no word list), widened to the word the last of them is in
-- (asus_learn's word segmentation of the Chinese around it) and, at the end
-- of the input, to the language model's last word.
-- Every span of Chinese units (at most MAX_RUN) that overlaps the word is
-- looked up by its keys in asus_learn. Always swallows the key.
local function forget_left(ctx, env, st)
  local learn = require("asus_learn")
  local units, caret
  if st then
    if st.ins then finish_insert(ctx, st) end
    units, caret = st.units, st.caret
  else
    units = units_of(ctx)
    caret = #units + 1
  end
  local u = caret - 1
  while u >= 1 and units[u].text == "" do u = u - 1 end
  if u < 1 or units[u].kind ~= "zh" then return kAccepted end
  local max = learn.MAX_RUN or 8
  -- The run of Chinese units around it.
  local a, b = u, u
  while a > 1 and u - a + 1 < 2 * max and units[a - 1].kind == "zh" and units[a - 1].e == units[a].s do a = a - 1 end
  while b < #units and b - u + 1 < 2 * max and units[b + 1].kind == "zh" and units[b + 1].s == units[b].e do b = b + 1 end
  local wa, wb = (u > a) and u - 1 or u, u  -- at least two characters
  local texts, owner = {}, {}  -- characters of the run, and the unit of each
  for k = a, b do
    for _, ch in ipairs(chars(units[k].text)) do texts[#texts + 1] = ch; owner[#owner + 1] = k end
  end
  local words = learn.words_of and learn.words_of(table.concat(texts))
  if words then
    local pos = 0
    for _, w in ipairs(words) do
      local n = utf8.len(w) or 0
      local first, last = owner[pos + 1], owner[pos + n]
      if first and last and first <= u and last >= u then wa, wb = math.min(wa, first), math.max(wb, last) end
      pos = pos + n
    end
  end
  if not st then
    local lw = last_word_start(ctx, units)
    if lw and lw >= a and lw <= u then wa = math.min(wa, lw) end
  end
  local spans = {}
  for i = math.max(a, wa - max + 1), wb do
    for j = math.max(i, wa), math.min(b, i + max - 1) do
      local parts = {}
      for k = i, j do parts[#parts + 1] = units[k].text end
      spans[#spans + 1] = { s = units[i].s, e = units[j].e, text = table.concat(parts), i = i, j = j }
    end
  end
  local input = ctx.input
  local found = learn.forget_spans(input, spans, ctx)
  if #found == 0 then return kAccepted end  -- nothing learned there
  local lo, hi
  for _, sp in ipairs(found) do
    learn.forget_user_phrase(env, input:sub(sp.s + 1, sp.e), sp.text)
    lo = math.min(lo or sp.i, sp.i)
    hi = math.max(hi or sp.j, sp.j)
  end
  if not st then
    -- Convert again from the forgotten word on (selections before it stay).
    local p = units[lo].s
    local _, past = locked_end(ctx, p)
    if past then
      with_busy(ctx, function()
        ctx:set_property(FIX, "0" .. FS .. "0" .. FS)
        ctx.input = input:sub(1, p)
        ctx.input = input
        ctx:set_property(FIX, "")
      end)
    end
    ctx:refresh_non_confirmed_composition()
    return kAccepted
  end
  -- With the cursor: the whole input converted afresh (asus_learn keeps the
  -- conversion it compares the commit with), and the forgotten units take
  -- their new text; everything else stays as the user left it.
  if ctx:get_option(EXPANDED) then
    ctx:set_property(SPAN, "")
    ctx:set_property(OPEN_END, "")
    set_list(ctx, false)
  end
  ctx:set_property("asus_edit_auto", "")
  lock_to(ctx, st, 0, true)
  save(ctx, nil)
  learn.hold(true, ctx)
  local ok = pcall(function()
    ctx:refresh_non_confirmed_composition()
    local fresh = {}
    for _, f in ipairs(units_of(ctx)) do fresh[f.s .. ":" .. f.e] = f.text end
    for k = lo, hi do
      local t = fresh[units[k].s .. ":" .. units[k].e]
      if t and t ~= "" then units[k].text = t end
    end
  end)
  learn.hold(false, ctx)
  if not ok then log.error("asus_edit: converting again after a forget failed") end
  apply(ctx, st)
  return kAccepted
end

function processor.func(key, env)
  local ctx = env.engine.context
  if key:release() or not ctx:is_composing() or ctx:get_option("ascii_mode") then return kNoop end
  if ctx.input:sub(1, 1) == "`" then return kNoop end
  local back = ctx.composition:back()
  if back and back:has_tag("prediction") then return kNoop end
  local code, mods = key.keycode, key.modifier
  local st = load(ctx)
  if not st and ctx:get_property(STATE) ~= "" then leave(ctx) end  -- input changed elsewhere
  local expanded = ctx:get_option(EXPANDED)

  if code == XK_BackSpace and key:shift() and not key:ctrl() and not key:alt() then
    return forget_left(ctx, env, st)
  end

  -- The list opened at the cursor.
  if st and expanded then
    local digit_pick = nil
    if mods == 0 and code >= 0x31 and code <= 0x39 then
      digit_pick = code - 0x31
    elseif mods == 0 and code >= 0xffb1 and code <= 0xffb9 then
      digit_pick = code - 0xffb1  -- numpad 1-9
    end
    if digit_pick ~= nil then
      local seg = ctx.composition:back()
      if seg and seg.menu then
        local page = env.engine.schema.page_size
        local index = seg.selected_index - seg.selected_index % page + digit_pick
        if seg.menu:prepare(index + 1) > index then picked(ctx, st, index) end
      end
      return kAccepted
    end
    if mods == 0 and (code == XK_space or code == XK_Return or code == XK_KP_Enter) then
      -- (Enter only picks: committing here left no way to change the next
      -- character. With the list closed it commits as always.)
      local seg = ctx.composition:back()
      if seg and seg.menu then
        local cand = seg:get_candidate_at(seg.selected_index)
        local as_it_is = cand ~= nil and cand.type == "edit"
        picked(ctx, st, seg.selected_index)
        -- ...but on the first row, the text as it is, there is nothing left
        -- to change: Enter commits the sentence (it took an Esc and another
        -- Enter, a key more for every sentence with one wrong character).
        if as_it_is and (code == XK_Return or code == XK_KP_Enter) and ctx:is_composing() then
          ctx:commit()
        end
      end
      return kAccepted
    end
    if mods == 0 and (code == XK_Left or code == XK_Right) then
      step_list(ctx, st, code == XK_Right and 1 or -1)
      return kAccepted
    end
    if code == XK_Escape then
      close_list(ctx)
      if ctx:get_property("asus_edit_auto") == "1" then
        -- Opened by Down at the end: Esc puts everything back as it was
        -- (nothing selected, as before Down).
        lock_to(ctx, st, 0)
        leave(ctx)
      end
      return kAccepted
    end
    return kNoop  -- arrows / paging browse the list (asus_keys, librime)
  end
  if expanded or mods ~= 0 and not (key:shift() and code >= 0x41 and code <= 0x5a) then
    return kNoop
  end

  if code == XK_Left or code == XK_Home then
    if not st then
      local units = units_of(ctx)
      if #units == 0 then return kNoop end
      st = { input = ctx.input, caret = #units + 1, units = units }
    end
    finish_insert(ctx, st)
    if code == XK_Home then
      st.caret = 1
      while st.caret < #st.units and st.units[st.caret].text == "" do st.caret = st.caret + 1 end
    else
      repeat st.caret = st.caret - 1 until st.caret <= 1 or st.units[st.caret].text ~= ""
      if st.caret < 1 then st.caret = 1 end
    end
    apply(ctx, st)
    return kAccepted
  end
  -- Down at the end of the input: the list for the last word, the one just
  -- typed, instead of a list that starts at the beginning of a long input.
  if code == XK_Down and not st then
    -- (No menu: every character was picked already. The last word again.)
    local menu = ctx:has_menu()
    local units = units_of(ctx)
    local caret = last_word_start(ctx, units) or (not menu and #units > 0 and #units) or nil
    -- Stray keys right before an unfinished last word are part of it (cc =
    -- a stray c + ㄏ: the list is for both, its Zhuyin row reads ㄏㄏ).
    while caret and caret > 1 and units[caret].kind == "zh" and units[caret - 1].kind == "stray"
        and units[caret - 1].e == units[caret].s and not ctx.input:find("[ 6347]", units[caret - 1].s + 1) do
      caret = caret - 1
    end
    if caret and (caret > 1 or not menu) then
      st = { input = ctx.input, caret = caret, units = units }
      open_list(ctx, st)
      ctx:set_property("asus_edit_auto", menu and "1" or "")
      return kAccepted
    end
    return kNoop  -- a single word: the ordinary list (asus_keys)
  end
  -- Right with the cursor already at the end: nothing to move to. (librime
  -- wrapped its own caret round to the start and showed a half-converted
  -- reading, ㄨi3cl3.)
  if code == XK_Right and not st then return kAccepted end
  if not st then return kNoop end

  if code == XK_Right then
    finish_insert(ctx, st)
    repeat st.caret = st.caret + 1 until st.caret > #st.units or st.units[st.caret].text ~= ""
    if st.caret > #st.units then
      lock_to(ctx, st, #st.input)
      leave(ctx)
    else
      apply(ctx, st)
    end
    return kAccepted
  end
  if code == XK_Escape or code == XK_End then
    finish_insert(ctx, st)
    lock_to(ctx, st, #st.input)
    leave(ctx)
    return kAccepted
  end
  if code == XK_Down then
    open_list(ctx, st)
    return kAccepted
  end
  if code == XK_BackSpace then
    if st.ins then
      -- Delete the last inserted key.
      local at = st.ins.e
      st.input = st.input:sub(1, at - 1) .. st.input:sub(at + 1)
      st.ins.e = st.ins.e - 1
      shift_units(st, at, -1)
      if st.ins.e == st.ins.s then st.ins = nil end
    elseif st.caret > 1 then
      local u = table.remove(st.units, st.caret - 1)
      st.input = st.input:sub(1, u.s) .. st.input:sub(u.e + 1)
      shift_units(st, u.e, u.s - u.e)
      st.caret = st.caret - 1
    else
      return kAccepted
    end
    if st.input == "" then
      leave(ctx)
      ctx:clear()
      return kAccepted
    end
    replace_input_and_apply(ctx, st)
    return kAccepted
  end
  if code == XK_Delete then
    finish_insert(ctx, st)
    if st.caret <= #st.units then
      local u = table.remove(st.units, st.caret)
      st.input = st.input:sub(1, u.s) .. st.input:sub(u.e + 1)
      shift_units(st, u.e, u.s - u.e)
      if st.input == "" then
        leave(ctx)
        ctx:clear()
        return kAccepted
      end
      replace_input_and_apply(ctx, st)
    end
    return kAccepted
  end
  if is_key_char(code, st) then
    -- Insert at the cursor.
    local at = st.ins and st.ins.e or caret_offset(st)
    if at >= #st.input and not st.ins then
      lock_to(ctx, st, #st.input)
      leave(ctx)
      return kNoop  -- at the end: ordinary typing
    end
    local ch = string.char(code)
    shift_units(st, at, 1)
    st.input = st.input:sub(1, at) .. ch .. st.input:sub(at + 1)
    st.ins = st.ins and { s = st.ins.s, e = st.ins.e + 1 } or { s = at, e = at + 1 }
    replace_input_and_apply(ctx, st)
    return kAccepted
  end
  return kNoop  -- Enter commits, punctuation commits then types (librime)
end

-- Filter -----------------------------------------------------------------------
-- Text around the cursor and the reading after it, for the bubble.
local function caret_comment(st)
  local before, after = {}, {}
  for i = math.max(1, st.caret - 3), st.caret - 1 do before[#before + 1] = st.units[i].text end
  for i = st.caret, math.min(#st.units, st.caret + 2) do after[#after + 1] = st.units[i].text end
  local u = st.units[st.caret]
  local r = ""
  if st.ins then
    r = reading(st.input:sub(st.ins.s + 1, st.ins.e))
  elseif u then
    r = (u.kind == "zh") and reading(st.input:sub(u.s + 1, u.e)) or ""
  end
  return table.concat(before) .. "｜" .. table.concat(after) .. (r ~= "" and ("  " .. r) or "")
end

-- Finished syllables at the start of keys, and how many keys they take.
local function head_syllables(keys)
  local out, pos = {}, 1
  while pos <= #keys do
    local found
    for len = math.min(5, #keys - pos + 1), 1, -1 do
      local s = keys:sub(pos, pos + len - 1)
      if zy.toned[s] or (zy.word_toned and zy.word_toned[s]) then found = len; break end
    end
    if not found then break end
    out[#out + 1] = keys:sub(pos, pos + found - 1)
    pos = pos + found
  end
  return out, pos - 1
end

local function filter_init(env)
  shared.retain(env)
end

local function filter_fini(env)
  shared.release(env)
end

local function convert(env, keys)
  return shared.convert(env.engine, keys)
end

local function filter(input, env)
  local ctx = env.engine.context
  local st = load(ctx)
  local fix = ctx:get_property(FIX) or ""
  local fs, fe, ftext = fix:match("^(%d+)" .. FS .. "(%d+)" .. FS .. "(.*)$")
  fs, fe = tonumber(fs), tonumber(fe)
  if not st and not fs then
    for cand in input:iter() do yield(cand) end
    return
  end
  local first, buffer = nil, {}
  -- No candidate twice (the current text, the sentence and the phrase are
  -- often the same word).
  local seen = {}
  -- The list at a Chinese character: its segment runs to the end of the
  -- input, and the letters of an English word or the digits of a number
  -- after it read as Zhuyin too (先 + download: 先看, 先考, 仙客... and 先
  -- itself on the second page). Nothing that reaches past the Chinese the
  -- cursor is in is listed, but the text as it is.
  local list_start, list_end
  if st and ctx:get_option(EXPANDED) then
    local u = st.units[st.caret]
    if u and u.kind == "zh" and tonumber(ctx:get_property(SPAN) or "") == u.s then
      local e = u.e
      for i = st.caret + 1, #st.units do
        local v = st.units[i]
        if v.kind ~= "zh" or v.s ~= e then break end
        e = v.e
      end
      if e < #st.input then list_start, list_end = u.s, e end
    end
  end
  local function out(c)
    if list_end and c.start == list_start and c._end > list_end and c.type ~= "edit" and c.type ~= "fixed" then
      return
    end
    local key = c.start .. ":" .. c._end .. ":" .. c.text
    if not seen[key] then seen[key] = true; yield(c) end
  end
  -- A digit key and a syllable read as a number and a character (2晚 for
  -- ㄉㄨㄢˇ: 2 + ㄨㄢˇ): the other characters of that syllable with the
  -- number, or 2碗 could not be had from the list.
  local function number_forms(a)
    local u = st and ctx:get_option(EXPANDED) and st.units[st.caret]
    if not u or u.kind ~= "zh" or u.s ~= a or tonumber(ctx:get_property(SPAN) or "") ~= a then return end
    local digit = u.text:match("^(%d)")
    local keys = st.input:sub(u.s + 1, u.e)
    if not digit or keys:sub(1, 1) ~= digit or not zy.toned[keys:sub(2)] then return end
    local tr = shared.translator(env.engine)
    if not tr then return end
    local rest = keys:sub(2)
    local seg = Segment(0, #rest)
    seg.tags = Set({ "abc" })
    local t = tr:query(rest, seg)
    if not t then return end
    local tw = ctx:get_option("zh_hant_tw") ~= false and not ctx:get_option("zh_hans") and shared.t2tw() or nil
    local n = 0
    for c in t:iter() do
      if c._end == #rest then
        local text = c.text
        if tw then text = tw:convert(text) or text end
        out(Candidate("number_zh", u.s, u.e, digit .. text, ""))
        n = n + 1
      end
      if n >= 12 then break end
    end
  end
  for cand in input:iter() do
    if not first then
      first = cand
      -- This translation's segment.
      local a, b = cand.start, cand._end
      for _, s in ipairs(segments(ctx)) do
        if s.start == a and s._end > s.start then b = s._end end
      end
      local synthetic
      if st and a >= (st.ins and st.ins.s or caret_offset(st)) or (st and st.ins and a == st.ins.s) then
        -- Current text of the units in [a, b), with the inserted keys converted.
        local covered, parts, ok = a, {}, true
        if st.ins and st.ins.s == a then
          local conv
          for c in input:iter() do  -- remaining candidates of this segment
            buffer[#buffer + 1] = c
            if not conv and c._end == st.ins.e then conv = c.text end
            if #buffer > 150 then break end
          end
          if first._end == st.ins.e then conv = first.text end
          -- Two or more syllables inserted: the candidate that covers exactly
          -- them is a dictionary phrase, however rare (ㄔ ㄗㄠˇ: 摛藻); the
          -- sentence that runs on through what follows reads them in context
          -- (吃早 + 飯), one character per syllable.
          local ins_keys = st.input:sub(st.ins.s + 1, st.ins.e)
          local ins_syl = syllables(ins_keys)
          if ins_syl and #ins_syl >= 2 and first._end > st.ins.e then
            local all = syllables(st.input:sub(first.start + 1, first._end))
            local fc = chars(first.text)
            if all and #all == #fc then conv = table.concat(fc, "", 1, #ins_syl) end
          end
          if not conv then
            -- Neither says how they read: a syllable still being typed (the
            -- ones before it must not turn back into Zhuyin meanwhile), or
            -- keys after the cursor that are no syllables. The finished
            -- syllables converted by themselves, then the unfinished one.
            local head, used = head_syllables(ins_keys)
            local text = #head > 0 and convert(env, ins_keys:sub(1, used))
            if text then conv = text .. reading(ins_keys:sub(used + 1)) end
          end
          conv = conv or reading(ins_keys)
          ctx:set_property("asus_edit_conv", conv)
          parts[1] = conv
          covered = st.ins.e
        end
        for _, u in ipairs(st.units) do
          if u.s >= covered and u.e <= b then
            if u.s ~= covered then ok = false end
            parts[#parts + 1] = u.text
            covered = u.e
          end
        end
        if ok and covered == b then
          local comment = (b == #ctx.input) and caret_comment(st) or ""
          synthetic = Candidate("edit", a, b, table.concat(parts), comment)
          synthetic.quality = 2000
        end
      end
      if fs and fs == a then out(Candidate("fixed", fs, fe, ftext, "")) end
      if synthetic then out(synthetic) end
      -- The list at a number / English word: its own forms first.
      local unit_end = tonumber((ctx:get_property(OPEN_END) or ""):match("^(%d+)"))
      if unit_end and st and a == caret_offset(st) then
        local front, rest = {}, {}
        for _, c in ipairs({ cand, table.unpack(buffer) }) do
          if c._end == unit_end and (c.type == "number" or c.type == "english") then
            front[#front + 1] = c
          else
            rest[#rest + 1] = c
          end
        end
        for c in input:iter() do
          if c._end == unit_end and (c.type == "number" or c.type == "english") then
            front[#front + 1] = c
          else
            rest[#rest + 1] = c
          end
          if #rest > 60 then break end
        end
        for _, c in ipairs(front) do out(c) end
        cand, buffer = rest[1], { table.unpack(rest, 2) }
      end
      if cand then out(cand) end
      for _, c in ipairs(buffer) do out(c) end
      number_forms(a)
    else
      out(cand)
    end
  end
end

-- The "fixed" candidate for select_fixed() also comes from a translator: the
-- filter only runs when something translates the span, and nothing does for
-- some (an English word typed in capitals, API).
local function translator(input, seg, env)
  local fix = env.engine.context:get_property(FIX) or ""
  local fs, fe, ftext = fix:match("^(%d+)" .. FS .. "(%d+)" .. FS .. "(.*)$")
  if fs and tonumber(fs) == seg.start then
    local fe_n = tonumber(fe)
    if fe_n and fe_n > seg.start then
      local c = Candidate("fixed", seg.start, fe_n, ftext, "")
      c.quality = 3000
      yield(c)
    end
  end
end

-- Current text of the units after key offset `p` (asus_list.lua), or nil
-- without an editing cursor.
local function text_after(ctx, p)
  local st = load(ctx)
  return st and text_between(st, p, #st.input) or nil
end

-- Key offset where the list open at the cursor starts (asus_compact.lua: its
-- Zhuyin row), when everything from there to the end is Chinese or stray
-- keys; nil otherwise.
local function list_keys(ctx)
  local st = load(ctx)
  if not st or st.ins or not ctx:get_option(EXPANDED) then return nil end
  local u = st.units[st.caret]
  if not u or tonumber(ctx:get_property(SPAN) or "") ~= u.s then return nil end
  local e = u.s
  for i = st.caret, #st.units do
    local v = st.units[i]
    if (v.kind ~= "zh" and v.kind ~= "stray") or v.s ~= e then return nil end
    e = v.e
  end
  return (e == #ctx.input) and u.s or nil
end

return { processor = processor, filter = { init = filter_init, func = filter, fini = filter_fini }, translator = translator,
         text_after = text_after, list_keys = list_keys }
