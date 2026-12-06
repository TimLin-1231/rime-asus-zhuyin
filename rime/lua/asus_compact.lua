-- asus_compact.lua
-- Compact candidate bubble, modelled after ASUS Smart Input.
--
-- While typing English, the typed word and up to three guesses are shown
-- (Tab takes the first, marked ⇥).
-- While typing, only the best candidate is shown (it is also previewed inline
-- via style/preedit_type: preview). If the input ends with an unfinished
-- syllable (no tone key yet), its Zhuyin reading is shown as the comment,
-- like the blue reading bubble in ASUS Smart Input.
-- Pressing Down (handled in asus_keys.lua) sets the _asus_expanded option and
-- this filter then passes the full candidate list through untouched, plus
-- the keys typed as Zhuyin (ㄔㄥˊㄕˋ) as the last row of the first page. The `
-- symbol keyboard (asus_symbols.lua) is always shown in full.
--
-- The keys typed so far follow the comment ("你好　su3cl3", Space shown as
-- ␣), so a key pressed wrongly can be spotted; asus_compact/show_keys: false
-- hides them.
--
-- Must be the last filter.

local EXPANDED = "_asus_expanded"
local EN_GUESSES = 3
local complete = require("asus_predict").complete
local list = require("asus_list")
local email_match = require("asus_email").match

-- Keyboard key -> Zhuyin symbol, from bopomofo.schema.yaml preedit_format.
local KEYS = "1qaz2wsxedcrfv5tgbyhnujm8ik,9ol.0p;/-"
local SYMBOLS = {
  "ㄅ", "ㄆ", "ㄇ", "ㄈ", "ㄉ", "ㄊ", "ㄋ", "ㄌ", "ㄍ", "ㄎ", "ㄏ", "ㄐ", "ㄑ", "ㄒ",
  "ㄓ", "ㄔ", "ㄕ", "ㄖ", "ㄗ", "ㄘ", "ㄙ", "ㄧ", "ㄨ", "ㄩ", "ㄚ", "ㄛ", "ㄜ", "ㄝ",
  "ㄞ", "ㄟ", "ㄠ", "ㄡ", "ㄢ", "ㄣ", "ㄤ", "ㄥ", "ㄦ",
}
local KEY_TO_ZHUYIN = {}
for i = 1, #KEYS do
  KEY_TO_ZHUYIN[KEYS:sub(i, i)] = SYMBOLS[i]
end

-- Reading of the trailing syllable that has no tone key yet ("" if none).
local function pending_reading(input)
  local tail = input:match("[^ 6347']*$") or ""
  local out = {}
  for i = 1, #tail do
    local z = KEY_TO_ZHUYIN[tail:sub(i, i)]
    if not z then return "" end
    out[#out + 1] = z
  end
  return table.concat(out)
end

local TONE_MARKS = { [" "] = "", ["6"] = "ˊ", ["3"] = "ˇ", ["4"] = "ˋ", ["7"] = "˙", ["'"] = "" }

-- Keys as Zhuyin with tone marks (first tone unmarked), nil if any key is
-- not a Zhuyin key.
local function as_zhuyin(keys)
  local out = {}
  for i = 1, #keys do
    local k = keys:sub(i, i)
    local z = KEY_TO_ZHUYIN[k] or TONE_MARKS[k]
    if not z then return nil end
    out[#out + 1] = z
  end
  local s = table.concat(out)
  return s ~= "" and s or nil
end

-- The Zhuyin row of the open list of seg, the last segment, when it is for
-- Chinese at the end of the input: its keys as Zhuyin. At the editing cursor
-- (Down at the end of a sentence lists its last word) only when the rest of
-- the input is Chinese (asus_edit.lua). In the ordinary list also the keys
-- of the stray keys dropped right before it (cc = a stray c + ㄏ gives ㄏㄏ),
-- which show nothing, so picking it gives what the row reads.
local function zhuyin_row(ctx, seg)
  if not seg:has_tag("abc") or seg._end ~= #ctx.input then return nil end
  for _, tag in ipairs({ "asus_en", "asus_num", "asus_stray", "asus_symbol", "asus_open" }) do
    if seg:has_tag(tag) then return nil end
  end
  local from = seg.start
  if (ctx:get_property("asus_edit") or "") ~= "" then
    if require("asus_edit").list_keys(ctx) ~= seg.start then return nil end
  else
    if ctx.caret_pos ~= #ctx.input then return nil end
    local ok, segs = pcall(function() return ctx.composition:toSegmentation():get_segments() end)
    if ok and segs then
      for i = #segs - 1, 1, -1 do
        local s = segs[i]
        local c = s:get_selected_candidate()
        if s._end ~= from or not s:has_tag("asus_stray") or (c and c.text ~= "") then break end
        from = s.start
      end
    end
  end
  local text = as_zhuyin(ctx.input:sub(from + 1))
  return text and Candidate("zhuyin", seg.start, #ctx.input, text, "") or nil
end

-- CJK Extension B+ and the compatibility supplement (e.g. 𦃕) are almost never
-- intended; librime's charset_filter is a no-op in 1.13.1 when listed in a
-- schema (it requires an empty name_space), so they are dropped here unless
-- the extended_charset option is on.
local function is_rare(text)
  for _, cp in utf8.codes(text) do
    if cp >= 0x20000 then return true end
  end
  return false
end

local MAX_KEYS = 24
local HINT_PROP = "asus_hint"

local function set_hint(ctx, text)
  if (ctx:get_property(HINT_PROP) or "") ~= text then
    ctx:set_property(HINT_PROP, text)
  end
end

local function init(env)
  local cfg = env.engine.schema.config
  local v = cfg:get_bool("asus_compact/show_keys")
  env.show_keys = (v == nil) or v
  env.cfg_raw_keys = (cfg:get_bool("asus_lang/raw_keys") == true)
  local ctx = env.engine.context
  if ctx and ctx.update_notifier then
    env.update_conn = ctx.update_notifier:connect(function(ctx)
      if not ctx:is_composing() then
        set_hint(ctx, "")
      end
      if ctx:get_option(EXPANDED) or (ctx:get_property("asus_edit") or "") ~= "" then
        env.raw_active = false
        return
      end
      local seg = ctx.composition:back()
      -- Only for the input the filter last made the two raw rows for: after
      -- BackSpace a kept segment keeps its old menu (one row, the filter does
      -- not run again), and row 1 would select nothing, so librime would show
      -- and commit the raw keys (su3xx, BackSpace twice: su3, not 你).
      if seg and seg.menu and env.raw_active == ctx.input then
        seg.selected_index = 1
      end
    end)
  end
end

local function fini(env)
  if env.update_conn then env.update_conn:disconnect() end
end

-- Typed keys for the bubble (the last MAX_KEYS of them).
local function typed(input)
  local s = input:gsub(" ", "␣")
  if #input > MAX_KEYS then
    s = "…" .. input:sub(-MAX_KEYS):gsub(" ", "␣")
  end
  return s
end

local function func(input, env)
  local ctx = env.engine.context
  local seg = ctx.composition:back()
  -- An AI correction shown (asus_fix.lua): its two rows as they are. (Spans
  -- with a typo fix carry the same tag, asus_lang.lua: not those.)
  if seg and seg:has_tag("asus_fix")
      and (ctx:get_property("asus_fix_shown") or ""):match("^([^\t]*)\t") == ctx.input then
    env.raw_active = false
    set_hint(ctx, "Enter/1 套用修正 · 2/Esc 保留原句")
    for cand in input:iter() do yield(cand) end
    return
  end
  local keep_rare = ctx:get_option("extended_charset")
  -- Exempt punct segments too: paired punctuation (" -> “/”, ' -> ‘/’) needs
  -- both candidates intact or librime logs punctuator.cc:223 missing candidate.
  if ctx:get_option(EXPANDED) or (seg and (seg:has_tag("asus_symbol") or seg:has_tag("punct") or seg:has_tag("asus_edit_fix"))) then
    env.raw_active = false
    -- Set the hint before yielding: librime pulls candidates lazily (only the
    -- first page), so code after the loop may never execute.
    if seg and seg:has_tag("asus_symbol") then
      set_hint(ctx, "按對應鍵輸入 · ↑↓/Tab 切分類 · Esc 關")
    elseif seg and (seg:has_tag("punct") or seg:has_tag("asus_edit_fix")) then
      set_hint(ctx, "")
    end
    -- (The highlighted row may stand in for a shorter candidate, with the
    -- text after it: asus_list.lua.)
    local zhuyin = ctx:get_option(EXPANDED) and seg and zhuyin_row(ctx, seg)
    local zhuyin_at = env.engine.schema.page_size - 1
    local row, first = -1, nil
    for cand in input:iter() do
      if keep_rare or not is_rare(cand.text) then
        -- (The filter runs for every segment's candidates: only the list of
        -- the last segment gets the row.)
        if zhuyin and cand.start ~= seg.start then zhuyin = nil end
        if zhuyin and cand.text == zhuyin.text then zhuyin = nil end
        if zhuyin and row + 1 == zhuyin_at then
          row = row + 1
          yield(zhuyin)
          zhuyin = nil
        end
        row = row + 1
        if not first then
          first = cand
          if ctx:get_option(EXPANDED) and seg and first.start == seg.start
              and not seg:has_tag("asus_symbol") then
            if (ctx:get_property("asus_edit") or "") ~= "" then
              set_hint(ctx, "1-9 選字 · ←→ 移字 · Shift+Del 忘詞 · Esc 收起")
            elseif first.type == "quick" then
              set_hint(ctx, "1-9 選格式 · Esc 收起")
            else
              set_hint(ctx, "1-9 選字 · ←→ 翻頁 · Shift+Del 忘詞 · Esc 收起")
            end
          end
        end
        yield(list.wrap(ctx, row, first, cand))
      end
    end
    if zhuyin and first then yield(zhuyin) end
    return
  end
  local reading = pending_reading(ctx.input:sub(1, ctx.caret_pos))
  local raw_keys = env.cfg_raw_keys or (ctx and ctx:get_option("raw_keys") == true)
  -- Raw keys mode, an earlier segment of the unfinished part: keys that do
  -- not make one syllable (dc = ㄎ + ㄏ) are split into several segments, and
  -- each one shows its own keys inline (a stray key would show nothing).
  local raw_done  -- keys up to the last tone key, when this applies
  if raw_keys and reading ~= "" and ctx.caret_pos == #ctx.input
      and (ctx:get_property("asus_edit") or "") == "" then
    raw_done = ctx.input:find("[ 6347'][^ 6347']*$") or 0
  end
  -- English: the typed word plus up to EN_GUESSES guesses, like a phone
  -- keyboard's suggestion bar. (Decided by the candidates themselves: this
  -- also runs for earlier segments, so composition:back() is not this one.)
  local english = 0
  local en_trailing = false
  local en_has_email = false
  local function finish_en_hint()
    if not en_trailing then return end
    if english > 1 then
      if ctx:get_option("ascii_mode") then
        set_hint(ctx, "Tab 補全 · ↓ 選字")
      elseif en_has_email then
        set_hint(ctx, "Tab 補全信箱 · ↓ 選字")
      else
        set_hint(ctx, "Tab 切中文 · 連按兩下 Tab 補全 · ↓ 選字")
      end
    elseif (ctx:get_property("asus_edit") or "") ~= "" then
      set_hint(ctx, "↓ 選字 · ←→ 移游標 · Shift+⌫ 忘詞 · Enter 送出")
    else
      set_hint(ctx, "")
    end
  end
  for cand in input:iter() do
    if raw_done and english == 0 and cand._end < #ctx.input then
      if cand._end > raw_done and cand.type ~= "english" and cand.type ~= "number" then
        local from = math.max(cand.start, raw_done)
        local _, n = ctx.input:sub(cand.start + 1, from):gsub("[ 6347]", "")
        local extra = 0
        if cand.comment == "數字" then
          _, extra = cand.text:gsub("%d", "")
        end
        local stop = utf8.offset(cand.text, n + extra + 1)
        local text = (stop and cand.text:sub(1, stop - 1) or cand.text) .. ctx.input:sub(from + 1, cand._end)
        yield(ShadowCandidate(cand, cand.type, text, cand.comment))
        return
      end
    end
    if english > 0 then
      if cand.type ~= "english" or english > EN_GUESSES then
        return
      end
      if cand.text:find("@", 1, true) then en_has_email = true end
      english = english + 1
      finish_en_hint()
      yield(cand)
    elseif cand.type == "english" then
      if cand._end == #ctx.input then
        env.raw_active = false
        en_trailing = true
      end
      english = 1
      finish_en_hint()
      yield(cand)
    elseif keep_rare or not is_rare(cand.text) then
      -- An earlier segment's candidate gets the comment for the input that
      -- ends with it: librime keeps that segment and its menu when BackSpace
      -- deletes the keys after it, and the filter does not run again, so the
      -- comment for the whole input stayed (su3xx, BackSpace twice: 你 with
      -- ㄌㄌ, the reading of the deleted xx).
      local inp, cand_reading = ctx.input, reading
      if ctx.caret_pos == #ctx.input and seg and cand.start < seg.start then
        inp = ctx.input:sub(1, cand._end)
        cand_reading = pending_reading(inp)
      end
      local comment = ""
      local cont
      if cand.type ~= "english" and cand.comment == "" then
        comment = cand_reading
        -- Autocomplete hint (Tab accepts, see asus_predict.lua).
        cont = cand_reading == "" and ctx:get_option("prediction") and complete(cand.text)
        if cont then comment = "⇥" .. cont end
      end
      -- A remembered email address starting with the keys typed (Tab types
      -- it, asus_email.lua).
      local mail = cand._end == #inp and email_match(inp)[1]
      if mail then comment = "⇥" .. mail end
      if env.show_keys and cand._end == #inp and inp ~= "" then
        comment = ((comment ~= "") and comment or cand.comment)
        comment = (comment ~= "" and (comment .. "　") or "") .. typed(inp)
      end
      local is_trailing = (cand._end == #ctx.input) and (ctx.caret_pos == #ctx.input)
      if is_trailing then
        if (ctx:get_property("asus_edit") or "") ~= "" then
          set_hint(ctx, "↓ 選字 · ←→ 移游標 · Shift+⌫ 忘詞 · Enter 送出")
        elseif mail then
          set_hint(ctx, "Tab 補全信箱 · ↓ 選字")
        elseif cont then
          set_hint(ctx, "連按兩下 Tab 補全 · ↓ 選字")
        else
          set_hint(ctx, "")
        end
      end
      -- (A shortcut, asus_shortcuts.lua, is shown and committed as its
      -- expansion in raw keys mode too: the owner's choice, 2026-11-18.)
      if raw_keys and is_trailing and reading ~= "" and cand.type ~= "number"
         and cand.type ~= "edit" and cand.type ~= "shortcut"
         and (ctx:get_property("asus_edit") or "") == "" then
        env.raw_active = ctx.input  -- the input these rows are for (see init)
        local tail = ctx.input:sub(1, ctx.caret_pos):match("[^ 6347']*$") or ""
        local prefix = ""
        if #tail > 0 and #cand.text >= #tail and cand.text:sub(-#tail) == tail then
          prefix = cand.text:sub(1, #cand.text - #tail)
        end
        local display_text = prefix ~= "" and (prefix .. "　" .. reading) or reading
        local comment_keys = env.show_keys and typed(ctx.input) or ""
        -- The email hint, as in the ordinary bubble (Tab still types it).
        if mail then
          comment_keys = "⇥" .. mail .. (comment_keys ~= "" and ("　" .. comment_keys) or "")
        end
        local cand0 = ShadowCandidate(cand, cand.type, display_text, comment_keys)
        local cand1 = ShadowCandidate(cand, cand.type, cand.text, "")
        yield(cand0)
        yield(cand1)
        return
      elseif is_trailing then
        env.raw_active = false
      end
      if comment ~= "" then
        yield(ShadowCandidate(cand, cand.type, cand.text, comment))
      else
        yield(cand)
      end
      return  -- compact: best candidate only
    end
  end
end

return { init = init, func = func, fini = fini }
