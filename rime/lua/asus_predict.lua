-- asus_predict.lua
-- Next-word prediction and autocomplete, iPhone / ASUS Smart Input style.
--
--   * After a commit, the likely next words are shown in the bubble (as gray
--     comments with empty candidate text, so nothing appears inline in the
--     document). Tab accepts the first one. Any other key dismisses the
--     prediction and is processed normally (Enter / BackSpace / punctuation
--     / the arrow keys go to the app: after a commit the arrows move the
--     caret in the document, e.g. to fix a character there; Right used to
--     accept, so every press added another predicted word).
--   * While composing (>= 2 characters converted), asus_compact.lua shows
--     "⇥ continuation"; Tab commits conversion + continuation (autocomplete).
--   * An unfinished English word shows "⇥ word" (asus_lang.lua); Tab completes it.
--
-- Data, built by tools/build_lang_data.py:
--   after a commit   opencc/asus_next_word.json (word -> next words, best
--                    first), from the collocations of the older Rime language
--                    model (zh-hant-t-essay-bgw); looked up with the last
--                    whole word of the committed text (opencc/asus_seg)
--   autocomplete     opencc/asus_next.json (prefix -> continuations), from
--                    McBopomofo phrases + personal words
-- Learned next words (lua/asus_learn.lua) come first in both. Only the last
-- few committed characters are kept, in memory, never written to disk.
--
-- processor  lua_processor@*asus_predict*processor  (first processor)
-- The option "prediction" (switch) turns it off.

local kRejected, kAccepted, kNoop = 0, 1, 2
local XK_Tab = 0xff09
local XK_Shift_L, XK_Shift_R, XK_Control_L, XK_Control_R = 0xffe1, 0xffe2, 0xffe3, 0xffe4

local learn = require("asus_learn")

local TAG = "prediction"
local MAX_PREFIX = 4   -- characters of text used as the key of asus_next
local HISTORY = 8      -- committed characters kept (enough to cut off the last word)
local SHOW = 3         -- predictions offered

local next_cc, word_cc
local shared = require("asus_shared")

local function open_cc(name)
  local ok, cc = pcall(Opencc, name)
  return ok and cc or false
end

-- Loading the OpenCC text dict takes ~140 ms; done at session start (init)
-- instead of on the first keystroke that needs it, which was a visible hitch.
local function load_next()
  if next_cc == nil then next_cc = open_cc("asus_next.json") end
  if word_cc == nil then word_cc = open_cc("asus_next_word.json") end
end

local function lookup(key)
  load_next()
  if not next_cc then return nil end
  local forms = next_cc:convert_word(key)
  if forms and #forms > 0 then return forms end
  return nil
end

-- Last n UTF-8 characters of s.
local function tail_chars(s, n)
  local starts = {}
  for p in utf8.codes(s) do starts[#starts + 1] = p end
  if #starts <= n then return s end
  return s:sub(starts[#starts - n + 1])
end

-- Continuations for text: the longest suffix (<= MAX_PREFIX chars) that is a
-- known prefix wins; shorter suffixes fill up the list.
-- min_len: shortest suffix of text used as the key (1 by default).
local function predict(text, limit, min_len)
  min_len = min_len or 1
  local out, seen = {}, {}
  -- Learned next words (lua/asus_learn.lua) come first.
  for _, w in ipairs(learn.predict(text, limit, min_len)) do
    seen[w] = true
    out[#out + 1] = w
  end
  if #out >= limit then return out end
  local cps = {}
  for _, cp in utf8.codes(text) do cps[#cps + 1] = cp end
  for len = math.min(MAX_PREFIX, #cps), min_len, -1 do
    local key = utf8.char(table.unpack(cps, #cps - len + 1, #cps))
    for _, w in ipairs(lookup(key) or {}) do
      if not seen[w] and not learn.banned(w) then
        seen[w] = true
        out[#out + 1] = w
        if #out >= limit then return out end
      end
    end
  end
  return out
end

-- The last word of text as opencc/asus_seg cuts it (我今天晚上 -> 晚上).
local function last_word(text)
  local seg_cc = shared.seg_cc()
  if not seg_cc or text == "" then return nil end
  local last
  for w in (seg_cc:convert(text) or ""):gmatch("[^|]+") do last = w end
  return last
end

-- Next words after committed text: the learned ones first, then the
-- language model's for its last whole word. Not the prefix table: after a
-- whole word it completes the word's last character into another word
-- (晚上 -> 上 -> 上面), which is hardly ever what comes next. tools/eval_ime.py
-- zh_next (dev, 409): next word first 1 -> 22, among the three 3 -> 44;
-- held out (431): 3 -> 19, 7 -> 32. Looking up the last 1-3 characters
-- instead of the last word gave 25 of 409 among the three (offline).
-- asus_predict/next_word_table: false goes back to the prefix table (evaluation).
local function predict_next(text, limit, use_word_table)
  if use_word_table == false then return predict(text, limit) end
  load_next()
  local out, seen = {}, {}
  for _, w in ipairs(learn.predict(text, limit, 1)) do
    seen[w] = true
    out[#out + 1] = w
  end
  if #out >= limit then return out end
  local last = last_word(text)
  local forms = last and word_cc and word_cc:convert_word(last)
  for _, w in ipairs(forms or {}) do
    if not seen[w] and not learn.banned(w) then
      seen[w] = true
      out[#out + 1] = w
      if #out >= limit then break end
    end
  end
  return out
end

local function is_cjk_text(s)
  local any = false
  for _, cp in utf8.codes(s) do
    if cp < 0x3400 or cp > 0x9fff then return false end
    any = true
  end
  return any
end

local function prediction_segment(ctx)
  if not ctx.composition then return nil end
  local comp = ctx.composition
  if comp:empty() then return nil end
  local seg = comp:back()
  if seg:has_tag(TAG) then return seg end
  return nil
end

-- also: a second tag (asus_english.lua marks its English words with one).
local function show(ctx, words, also)
  local seg = Segment(0, 0)
  seg.tags = Set({ TAG, also })
  local menu = Menu()
  menu:add_translation(Translation(function()
    for _, w in ipairs(words) do
      -- Empty text: the inline preview stays empty; the word is the comment.
      yield(Candidate(TAG, 0, 0, "", w))
    end
  end))
  seg.menu = menu
  ctx.composition:push_back(seg)
  local n = math.min(#words, SHOW)
  if n >= 2 then
    ctx:set_property("asus_hint", "Tab 首選 · Ctrl+1-" .. n .. " 選詞")
  elseif n == 1 then
    ctx:set_property("asus_hint", "Tab 接受預測")
  end
end

local processor = {}

function processor.init(env)
  load_next()
  shared.seg_cc()
  env.use_word_table = env.engine.schema.config:get_bool("asus_predict/next_word_table") ~= false
  local ctx = env.engine.context
  env.history = ""
  env.pending = false
  env.suppress_predict = false
  env.commit_conn = ctx.commit_notifier:connect(function(c)
    local text = c:get_commit_text() or ""
    if is_cjk_text(text) then
      env.history = tail_chars(env.history .. text, HISTORY)
      if not env.suppress_predict then env.pending = true end
    else
      env.history, env.pending = "", false
    end
  end)
  env.update_conn = ctx.update_notifier:connect(function(c)
    if not env.pending or env.suppress_predict or c.input ~= "" or not c.composition:empty() then return end
    env.pending = false
    if c:get_option("ascii_mode") or not c:get_option("prediction") then return end
    local words = predict_next(env.history, SHOW, env.use_word_table)
    if #words > 0 then show(c, words) end
  end)
end

-- Commit `text` through the engine, then predict after it (used for accepted
-- predictions and autocomplete continuations, which bypass the context).
local function commit_and_predict(env, text)
  local ctx = env.engine.context
  env.engine:commit_text(text)
  learn.committed(text, ctx)  -- (the left context of the next composition there)
  env.history = tail_chars(env.history .. text, HISTORY)
  if ctx:get_option("prediction") then
    local words = predict_next(env.history, SHOW, env.use_word_table)
    if #words > 0 then show(ctx, words) end
  end
end

function processor.fini(env)
  if env.commit_conn then env.commit_conn:disconnect() end
  if env.update_conn then env.update_conn:disconnect() end
end

-- Autocomplete: best continuation of a conversion of >= 2 characters.
-- Only from the last two or more characters: a single one is too little to
-- go on (一點嗎 + ⇥啡 from 嗎啡).
local function complete(text)
  if not is_cjk_text(text) or utf8.len(text) < 2 then return nil end
  return predict(text, 1, 2)[1]
end

function processor.func(key, env)
  local ctx = env.engine.context
  if key:release() then return kNoop end
  local code = key.keycode
  local seg = prediction_segment(ctx)

  if not seg then
    -- Autocomplete while composing: Tab = conversion + continuation.
    if code == XK_Tab and key.modifier == 0 and ctx:is_composing()
        and not ctx:get_option("ascii_mode") and ctx.input:sub(1, 1) ~= "`" then
      local last = ctx.composition:back()
      -- English: take the first guess, a completion or a spelling fix
      -- ("pyth" + Tab -> python, "recieve" + Tab -> receive).
      if last and last:has_tag("asus_en") and last.menu then
        local typed = ctx.input:sub(last.start + 1, last._end)
        local word = require("asus_lang").first_guess(typed, ctx)
        if word then
          last.menu:prepare(9)
          for i = 0, 8 do
            local c = last:get_candidate_at(i)
            if not c then break end
            if c.text == word then
              last.selected_index = i
              env.pending = false
              env.suppress_predict = true
              ctx:commit()
              env.suppress_predict = false
              env.pending = false
              ctx:clear()
              return kAccepted
            end
          end
        end
        return kNoop
      end
      local text = ctx:get_commit_text()
      local cont = complete(text)
      if cont then
        learn.accepted(text, cont)
        env.pending = false
        env.suppress_predict = true
        ctx:commit()          -- learns the conversion; history gets `text`
        env.suppress_predict = false
        env.pending = false
        ctx:clear()
        commit_and_predict(env, cont)
        return kAccepted
      end
    end
    return kNoop
  end

  if code == XK_Shift_L or code == XK_Shift_R or code == XK_Control_L or code == XK_Control_R then
    return kNoop  -- modifiers alone keep the prediction (double-Shift still works)
  end
  if key.modifier == 0 and code == XK_Tab then
    seg.menu:prepare(SHOW)
    local cand = seg:get_candidate_at(seg.selected_index)
    local word = cand and cand.comment or ""
    ctx:clear()
    if word ~= "" then
      learn.accepted(env.history, word)
      commit_and_predict(env, word)
    end  -- chains predictions
    return kAccepted
  end
  -- Ctrl+1..3 (or numpad Ctrl+1..3) picks the 1st/2nd/3rd predicted word.
  if key:ctrl() and not key:alt() and not key:shift() then
    local pick_idx
    if code >= 0x31 and code <= 0x33 then
      pick_idx = code - 0x31
    elseif code >= 0xffb1 and code <= 0xffb3 then
      pick_idx = code - 0xffb1
    end
    if pick_idx ~= nil then
      seg.menu:prepare(SHOW)
      local cand = seg:get_candidate_at(pick_idx)
      local word = cand and cand.comment or ""
      if word ~= "" then
        ctx:clear()
        learn.accepted(env.history, word)
        commit_and_predict(env, word)
        return kAccepted
      end
    end
  end
  -- Anything else: drop the prediction, then let the key be processed as if
  -- nothing were showing.
  ctx:clear()
  ctx:set_property("asus_hint", "")
  env.history = ""
  return kNoop
end

return { processor = processor, complete = complete, predict = predict, predict_next = predict_next,
         show = show }
