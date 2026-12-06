-- asus_learn.lua
-- Self-learning on top of Rime's own user dictionary. Everything is stored
-- locally in asus_learn.userdb (LevelDB, in the Rime user folder).
--
--   * Corrections: when the user changes a conversion (picks candidates) and
--     commits, each changed word becomes a pair "rejected -> chosen" for the
--     same Zhuyin keys, together with the characters around it. The filter
--     then rewrites later conversions that contain the rejected text:
--       - same left or right neighbour as when learned: right away
--       - anywhere: corrected twice, or once and never the other way round
--         (asus_learn/global_after: 2 drops the "once" case) -- but never
--         when the rejected word is one the user types themselves (seen in
--         their commits, "w" entries): 城市 stays 城市 after learning 程式
--     A rewritten conversion is marked 學 in the bubble.
--     A single character, or a pair differing only in 在/再/的/得/地, only
--     changes when both neighbours match. Correcting a rewrite back counts
--     against it; the unrewritten conversion stays second in the menu.
--     The left neighbour of a new composition is the last character
--     committed right before it (他跑 committed, then ㄉㄜ˙ㄏㄣˇㄎㄨㄞˋ: 跑), when
--     learning and when rewriting; see "Committed text as left context".
--     (asus_learn/committed_context: false makes it "" as before.)
--   * English: letters committed as typed (Ctrl+Enter / Shift+Enter) and
--     English words committed inline; asus_lang.lua prefers them over Zhuyin
--     and Tab completes them.
--   * Next words: commits are split into words (opencc/asus_seg); a word pair
--     seen twice, or a prediction accepted once, is predicted first by
--     asus_predict.lua.
--   * Email addresses: every address committed (or typed in English mode,
--     lua/asus_email.lua) is remembered, together with rime/emails.txt, so
--     typing the first few characters offers the whole address.
--   * After a number: the word picked from the list right after a number
--     (第3 + ㄐㄧˊ: 集, not 級) is what asus_lang.lua proposes the next time
--     the same character precedes the number.
--   * Number or Chinese: for a digit key that is also a Zhuyin initial
--     (5 + ㄨㄢˋ: 5萬 or 賺), the reading picked from the list is remembered
--     for that syllable after that character.
--   * Shift+Delete / Ctrl+Delete on the highlighted candidate (or prediction)
--     forgets what was learned about it, including Rime's own user phrase.
--   * Shift+BackSpace in the composition (asus_edit.lua) forgets the
--     corrections that produced the word left of the editing cursor (or at
--     the end): forget_spans() looks the "c" entries up by those keys (a
--     prefix query and an "r" fetch per span, never a scan) and drops the
--     pairs whose new text is what is shown there, with their "x" context
--     and "r" reverse entries; forget_user_phrase() deletes Rime's own user
--     phrase for it. When that input is committed, the conversion shown
--     after forgetting is not learned as a correction back (a pick there is).
-- Weights halve every half_life_days (asus_learn/half_life_days, default 90).
-- With a sync_dir in installation.yaml, lua/asus_sync.lua shares all of this
-- with the user's other devices (snapshots in a cloud folder); forgetting
-- then also records tombstones there, so an older copy does not come back.
--
--   processor  lua_processor@*asus_learn*processor  (before asus_keys)
--   filter     lua_filter@*asus_learn*filter        (after asus_grammar)
-- asus_learn/enabled: false turns all of it off (used by the evaluation).

local zy = require("asus_zhuyin_data")
local sync = require("asus_sync")
local shared = require("asus_shared")

local kAccepted, kNoop = 1, 2
local XK_Delete, XK_space, XK_Return, XK_KP_Enter = 0xffff, 0x20, 0xff0d, 0xff8d
local EXPANDED = "_asus_expanded"  -- set by asus_keys.lua while the menu is expanded

local MAX_PAIR = 4        -- characters in a learned pair (sub-words of a pick)
local MAX_RUN = 8         -- longest changed run learned as a whole
local PRUNE = 0.05        -- weights below this are dropped
local KEEP_NEXT = 8       -- next words kept per previous word
local NEXT_SHOW = 1.5     -- weight a next word needs to be predicted
local OWN_WORD = 0.9      -- commits that make a word the user's own (one, slightly decayed)
local EN_SHOW = 0.9       -- weight an English word needs to be preferred
local MAX_EN = 2000       -- learned English words kept in memory
local MAX_EMAIL = 500     -- learned email addresses kept in memory
local EMAIL_LIST_W = 100  -- weight of an address listed in rime/emails.txt

-- Shared by all sessions (librime-lua runs one Lua state per process).
local db
local enabled = true
local half_life = 90 * 86400
local global_after = 1   -- corrections before a pair applies everywhere (if never undone)
local en_words           -- lower-case key -> {word=, w=, t=}
local emails             -- lower-case address -> {text=, w=}
local known_k            -- set of Zhuyin key strings present in c/p/r entries (fast skip)
local committed_context = true   -- asus_learn/committed_context

-- Fallback per-session state when called without a Context (e.g. unit helpers).
local fallback_state = {
  orig = nil, applied = nil, forgot = nil, holding = false,
  last_char = "", last_text = "", last_time = 0, comp_left = "", comp_prefix = "", key_clean = true,
}

local function lstate(ctx)
  local st = ctx and shared.session(ctx)
  return st and st.learn or fallback_state
end

-- Storage helpers ------------------------------------------------------------
-- Values are "name w t|name w t|..." (names never contain spaces or "|"):
-- weight w as of time t, the last time that entry changed. An entry that is
-- written back unchanged keeps its own text and time (asus_sync.lua relies
-- on the times: an entry older than a tombstone is the forgotten copy).
local function decayed(w, t, now)
  return w * 0.5 ^ (math.max(0, now - t) / half_life)
end

local EMPTY = {}  -- read-only empty map returned on misses (avoids per-miss GC tables)
local as_read = setmetatable({}, { __mode = "k" })  -- parsed map -> {name = {weight, item}}

local function parse(v, now, mutable)
  if not v or v == "" then return mutable and {} or EMPTY end
  local out, read = {}, {}
  for item in v:gmatch("[^|]+") do
    local name, w, t = item:match("^(.-) ([%d%.e%-]+) (%d+)$")
    if name then
      local cur = decayed(tonumber(w), tonumber(t), now)
      if cur >= PRUNE then
        out[name] = cur
        read[name] = { cur, item }
      end
    end
  end
  as_read[out] = read
  return out
end

local function serialize(map, now, keep)
  local read = as_read[map] or {}
  local names = {}
  for name in pairs(map) do names[#names + 1] = name end
  table.sort(names, function(a, b) return map[a] > map[b] end)
  local parts = {}
  for i, name in ipairs(names) do
    if keep and i > keep then break end
    local r = read[name]
    parts[#parts + 1] = (r and r[1] == map[name]) and r[2]
                        or string.format("%s %.3f %d", name, map[name], now)
  end
  return table.concat(parts, "|")
end

local function fetch(key, now)
  if not db then return EMPTY end
  return parse(db:fetch(key), now, false)
end

local function fetch_mut(key, now)
  if not db then return {} end
  return parse(db:fetch(key), now, true)
end

local function store(key, map, now, keep)
  local v = serialize(map, now, keep)
  if v == "" then db:erase(key) else db:update(key, v) end
end

local function bump(key, name, inc, now, keep)
  if not db then return end
  local map = fetch_mut(key, now)
  map[name] = (map[name] or 0) + inc
  store(key, map, now, keep)
end

-- Text helpers ---------------------------------------------------------------
local function chars(s)
  local out = {}
  for _, cp in utf8.codes(s) do out[#out + 1] = utf8.char(cp) end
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

-- Fully toned Zhuyin keys -> syllables and the byte offset where each starts
-- (0-based, plus one past the end); nil if the keys are not all syllables.
local function syllables(input)
  local out, starts, pos = {}, {}, 1
  while pos <= #input do
    local found
    for len = math.min(5, #input - pos + 1), 1, -1 do
      local s = input:sub(pos, pos + len - 1)
      -- (word_toned: ㄒㄧ˙ of 東西, a syllable no single character has.)
      if zy.toned[s] or (zy.word_toned and zy.word_toned[s]) then found = s; break end
    end
    if not found then return nil end
    out[#out + 1] = found
    starts[#starts + 1] = pos - 1
    pos = pos + #found
  end
  starts[#starts + 1] = #input
  return out, starts
end

local function words_of(text)
  local seg_cc = shared.seg_cc()
  if not seg_cc or not is_cjk_text(text) then return nil end
  local out = {}
  for w in (seg_cc:convert(text) or ""):gmatch("[^|]+") do out[#out + 1] = w end
  return out
end

local function is_word(s)
  local seg_cc = shared.seg_cc()
  local forms = seg_cc and seg_cc:convert_word(s)
  return forms ~= nil and #forms > 0
end

-- Setup ----------------------------------------------------------------------
local function load_english()
  en_words = {}
  if not db then return end
  local now = os.time()
  local q = db:query("e\t")
  if not q then return end
  local n = 0
  for k, v in q:iter() do
    if k:sub(1, 2) ~= "e\t" then break end
    for word, w in pairs(parse(v, now)) do
      en_words[k:sub(3)] = { word = word, w = w }
      n = n + 1
    end
    if n >= MAX_EN then break end
  end
  q = nil
  collectgarbage()  -- release the LevelDB iterator now, not at some later GC
end

-- Email addresses ------------------------------------------------------------
local EMAIL = "^[%w][%w._%%+%-]*@[%w%-]+%.[%w.%-]*%a$"
local function is_email(s)
  return #s <= 254 and s:match(EMAIL) ~= nil and not s:find("..", 1, true)
end

local function load_emails()
  emails = {}
  local f = io.open(rime_api.get_user_data_dir() .. "/emails.txt", "r")
  if f then
    for line in f:lines() do
      local e = line:gsub("^%s+", ""):gsub("%s+$", "")
      if e:sub(1, 1) ~= "#" and is_email(e) then
        emails[e:lower()] = { text = e, w = EMAIL_LIST_W }
      end
    end
    f:close()
  end
  if not db then return end
  local now = os.time()
  local q = db:query("m\t")
  if not q then return end
  local n = 0
  for k, v in q:iter() do
    if k:sub(1, 2) ~= "m\t" then break end
    for text, w in pairs(parse(v, now)) do
      local key = k:sub(3)
      local cur = emails[key]
      emails[key] = { text = cur and cur.text or text, w = w + (cur and cur.w or 0) }
      n = n + 1
    end
    if n >= MAX_EMAIL then break end
  end
  q = nil
  collectgarbage()  -- release the LevelDB iterator now
end

-- Remember an address the user typed (w: how much this use counts).
local function learn_email(text, w)
  if not enabled or not db or not emails or not is_email(text) then return end
  local now = os.time()
  local key = text:lower()
  bump("m\t" .. key, text, w or 1, now, 1)
  local cur = emails[key]
  local learned = fetch("m\t" .. key, now)[text] or 0
  emails[key] = { text = text, w = learned + ((cur and cur.w >= EMAIL_LIST_W) and EMAIL_LIST_W or 0) }
end

-- Addresses starting with `prefix` (any case), most used first.
local function emails_for(prefix, limit)
  if not enabled or not emails or prefix == "" then return {} end
  local p = prefix:lower()
  local list = {}
  for k, e in pairs(emails) do
    if #k > #p and k:sub(1, #p) == p then list[#list + 1] = e end
  end
  table.sort(list, function(a, b)
    if a.w ~= b.w then return a.w > b.w end
    return a.text < b.text
  end)
  local out = {}
  for i = 1, math.min(limit or 3, #list) do out[i] = list[i].text end
  return out
end

local function forget_email(text)
  if not db or not emails then return end
  db:erase("m\t" .. text:lower())
  sync.forgot("m\t" .. text:lower())
  emails[text:lower()] = nil
end

-- Every write tells asus_sync.lua that there is something new to export.
local raw_db
local function tracked(d)
  return {
    fetch = function(_, k) return d:fetch(k) end,
    query = function(_, prefix) return d:query(prefix) end,
    update = function(_, k, v) sync.changed(); shared.bump_epoch(); return d:update(k, v) end,
    erase = function(_, k) sync.changed(); shared.bump_epoch(); return d:erase(k) end,
  }
end

local function load_known_keys()
  known_k = {}
  if not db then return end
  for _, prefix in ipairs({ "c\t", "p\t", "r\t" }) do
    local q = db:query(prefix)
    if q then
      for k in q:iter() do
        if k:sub(1, 2) ~= prefix then break end
        local tab2 = k:find("\t", 3, true)
        local key = tab2 and k:sub(3, tab2 - 1) or k:sub(3)
        if key ~= "" then known_k[key] = true end
      end
    end
    q = nil
  end
  collectgarbage()  -- release LevelDB iterators now
end

-- The database stays open for the life of the process (all sessions share
-- it); every update is written to LevelDB's log right away.
local function open(config)
  local e = config:get_bool("asus_learn/enabled")
  enabled = (e == nil) or e
  local days = tonumber(config:get_string("asus_learn/half_life_days") or "")
  if days then half_life = days * 86400 end
  global_after = tonumber(config:get_string("asus_learn/global_after") or "") or global_after
  committed_context = config:get_bool("asus_learn/committed_context") ~= false
  if not enabled then return end
  if db == nil then
    local ok, d = pcall(UserDb, "asus_learn", "userdb")
    if ok and d and d:open() then raw_db, db = d, tracked(d) else db = false end
    load_english()
    load_emails()
    load_known_keys()
    -- Multi-device sync (lua/asus_sync.lua): import and export at start.
    if raw_db then
      local ok2, err = pcall(sync.start, {
        db = function() return raw_db end,
        half_life = function() return half_life end,
        prune = PRUNE,
        keep = { e = 1, m = 1, n = KEEP_NEXT },
        reload = function() load_english(); load_emails(); load_known_keys(); shared.bump_epoch() end,
      }, config)
      if not ok2 and log then log.error("asus_learn.lua: sync: " .. tostring(err)) end
    end
  end
  shared.seg_cc()
end

-- Corrections ----------------------------------------------------------------
-- Pairs that only differ in these characters (我再→我在) follow the 在/再 rule
-- of asus_grammar.lua: context only, both neighbours must match.
local GRAMMAR = { ["在"] = true, ["再"] = true, ["的"] = true, ["得"] = true, ["地"] = true }

local function is_grammar_pair(x, c)
  local xs, cs = chars(x), chars(c)
  if #xs ~= #cs then return false end
  local any = false
  for i = 1, #xs do
    if xs[i] ~= cs[i] then
      if not (GRAMMAR[xs[i]] and GRAMMAR[cs[i]]) then return false end
      any = true
    end
  end
  return any
end

local function context_only(x, c)
  local xs, cs = chars(x), chars(c)
  if #xs == 1 then return true end
  for i = 1, #xs do
    if xs[i] ~= cs[i] and not (GRAMMAR[xs[i]] and GRAMMAR[cs[i]]) then return false end
  end
  return true
end

-- Should text x (keys k, between characters l and r) become something else?
-- Does the user type x themselves (a word of their recent commits)?
local function own_word(x, now)
  return (fetch("w\t" .. x, now).n or 0) >= OWN_WORD
end

-- Non-empty neighbour context score (never match empty start/end "").
local function ctx_score(map, l, r)
  local lv = (l ~= "") and (map["L" .. l] or 0) or 0
  local rv = (r ~= "") and (map["R" .. r] or 0) or 0
  return math.max(lv, rv)
end

-- Both-neighbour context score for context_only pairs (supports both new
-- "B<l>/<r>" and legacy "B<l><r>" keys; never matches empty l and empty r).
-- For non-GRAMMAR 1-char words (e.g. 隊+很強), a 2-char right context "R2<r><r2>"
-- also matches (practically a 3-char phrase).
local function both_score(map, l, r, r2, allow_r2)
  local s = 0
  if l ~= "" or r ~= "" then
    s = map["B" .. l .. "/" .. r] or map["B" .. l .. r] or 0
  end
  if allow_r2 and r ~= "" and r2 and r2 ~= "" then
    s = math.max(s, map["R2" .. r .. r2] or 0)
  end
  return s
end

-- Pure-LM contextual cohesion (one-sided octagram PMI) of `expected` at
-- syl[i..j]. Positive (> 0) means the base language model has a genuine
-- n-gram collocation linking `expected` directly to its left 2-syllable or
-- right 1-syllable neighbour (保持+中立 +5.16, 廚房很+潔淨 +1.31, 城市+裡 +4.88,
-- 還好+嗎 +3.39), whereas unrelated contexts score <= 0 (這個+城市 -5.58,
-- 中立+火車 -24, 關停+說他 -24).
local COHESION_PROTECT = 0.0

local function pmi_cohesion(engine, syl, i, j, expected)
  if not engine then return -999 end
  local kx = table.concat(syl, "", i, j)
  local wx, nx = shared.clean_weight(engine, kx)
  if not wx or nx > 1 then return -999 end
  local best = -999
  local span_len = j - i + 1
  -- Left 2-syllable collocation: kl + kx (e.g. 保持+中立, 廚房很+潔淨, 還好+嗎)
  if i > 1 then
    local lo = math.max(1, i - 2)
    local kl = table.concat(syl, "", lo, i - 1)
    local wkeys = kl .. kx
    local wt = shared.clean_convert(engine, wkeys)
    local wcs = wt and chars(wt) or nil
    local off = i - lo
    if wcs and #wcs == j - lo + 1 and table.concat(wcs, "", off + 1, off + span_len) == expected then
      local wl = shared.clean_weight(engine, kl)
      local ww = shared.clean_weight(engine, wkeys)
      if wl and ww then best = math.max(best, ww - wl - wx) end
    end
  end
  -- Right 1-syllable collocation: kx + kr1 (e.g. 城市+裡, 對+很)
  if j < #syl then
    local kr = syl[j + 1]
    local wkeys = kx .. kr
    local wt = shared.clean_convert(engine, wkeys)
    local wcs = wt and chars(wt) or nil
    if wcs and #wcs == span_len + 1 and table.concat(wcs, "", 1, span_len) == expected then
      local wr = shared.clean_weight(engine, kr)
      local ww = shared.clean_weight(engine, wkeys)
      if wr and ww then best = math.max(best, ww - wx - wr) end
    end
  end
  return best
end

local function is_strongly_cohesive(engine, syl, i, j, text, get_clean)
  local clean_cs, clean_at = get_clean()
  if not (clean_cs and clean_at and clean_at[i - 1] and clean_at[j]) then return false end
  if table.concat(clean_cs, "", i, j) ~= text then return false end
  return pmi_cohesion(engine, syl, i, j, text) > COHESION_PROTECT
end

local function decide(k, x, l, r, r2, now, engine, syl, i, j, get_clean)
  local cands = fetch("c\t" .. k .. "\t" .. x, now)
  local own = nil       -- looked up once, only when needed
  local cohesive = nil  -- looked up once, only when needed
  local best, best_score
  for c, wf in pairs(cands) do
    local wr = fetch("c\t" .. k .. "\t" .. c, now)[x] or 0
    local strict = context_only(x, c)
    local f = fetch("x\t" .. k .. "\t" .. x .. "\t" .. c, now)
    local b = fetch("x\t" .. k .. "\t" .. c .. "\t" .. x, now)
    local ok
    if strict then
      local allow_r2 = not is_grammar_pair(x, c)
      ok = both_score(f, l, r, r2, allow_r2) > both_score(b, l, r, r2, allow_r2) + 0.1
    else
      ok = ctx_score(f, l, r) > ctx_score(b, l, r) + 0.1
    end
    if not ok and not strict then
      local global_ok = (wf >= 1.5 and wf > wr + 1)
          or (global_after <= 1 and wf >= 0.9 and wr < PRUNE)
      if global_ok then
        if own == nil then own = own_word(x, now) end
        ok = not own
        if ok and wf < 1.5 then
          if cohesive == nil then cohesive = is_strongly_cohesive(engine, syl, i, j, x, get_clean) end
          ok = not cohesive
        end
      end
    end
    if ok and (best_score == nil or wf - wr > best_score
               or (wf - wr == best_score and c < best)) then  -- ties: stable order
      best, best_score = c, wf - wr
    end
  end
  if best or j <= i then return best end
  -- Key-based fallback ("p\t<k>"): when the user learned c for keys k over a
  -- different wrong homophone (含式 -> 函式, 自豪 -> 志豪) and a new sentence
  -- produces another non-cohesive homophone (韓式, 治豪, 地回).
  local p_cands = fetch("p\t" .. k, now)
  for c, wf in pairs(p_cands) do
    if c ~= x and not context_only(x, c) then
      local wr = fetch("c\t" .. k .. "\t" .. c, now)[x] or 0
      local global_ok = (wf >= 1.5 and wf > wr + 1)
          or (global_after <= 1 and wf >= 0.9 and wr < PRUNE)
      if global_ok then
        if own == nil then own = own_word(x, now) end
        if not own then
          if cohesive == nil then cohesive = is_strongly_cohesive(engine, syl, i, j, x, get_clean) end
          if not cohesive then
            if best_score == nil or wf - wr > best_score
                or (wf - wr == best_score and c < best) then
              best, best_score = c, wf - wr
            end
          end
        end
      end
    end
  end
  return best
end

-- Check whether terra_pinyin.userdb overrode the pure language model's text
-- `m` with a previously learned `x` in a context where `x` should not apply
-- (context_only pair, user's own rival word, broken LM word boundary, or
-- strong LM collocation for `m`). Never reverts when the pure LM itself
-- prefers `x` or when asus_tw/asus_grammar produced `x`.
local function revert(k, x, l, r, r2, now, engine, syl, i, j, cand, get_clean, get_gen)
  if cand and cand.type == "typo" then return nil end
  local orig_w = db:fetch("r\t" .. k .. "\t" .. x)
  if not orig_w or orig_w == "1" or orig_w == x then return nil end
  local gen_cs = get_gen()
  if gen_cs and table.concat(gen_cs, "", i, j) ~= x then return nil end
  local clean_cs, clean_at = get_clean()
  if not clean_cs then return nil end
  local m = table.concat(clean_cs, "", i, j)
  if m == x then return nil end
  local strict = context_only(m, x)
  local f1 = fetch("x\t" .. k .. "\t" .. m .. "\t" .. x, now)
  local b1 = fetch("x\t" .. k .. "\t" .. x .. "\t" .. m, now)
  local f2 = (orig_w ~= m) and fetch("x\t" .. k .. "\t" .. orig_w .. "\t" .. x, now) or EMPTY
  local b2 = (orig_w ~= m) and fetch("x\t" .. k .. "\t" .. x .. "\t" .. orig_w, now) or EMPTY
  if strict then
    local allow_r2 = not is_grammar_pair(m, x)
    if both_score(f1, l, r, r2, allow_r2) > both_score(b1, l, r, r2, allow_r2) + 0.1
        or both_score(f2, l, r, r2, allow_r2) > both_score(b2, l, r, r2, allow_r2) + 0.1 then
      return nil
    end
    -- Grammar pairs (在/再/的/得/地) always require matching context.
    if is_grammar_pair(m, x) then return m end
    -- A standalone 1-char composition (e.g. 嗎 after 這樣可以+) has no
    -- internal context for PMI, so require matching neighbour context.
    if #syl == 1 then return m end
    -- Non-grammar 1-char userdb overrides: revert when the pure LM's char
    -- sits inside an intact word (一定, 決定, 不+要, 走+向) or has strong
    -- contextual collocation (還好+嗎, 對+很多); otherwise keep (志豪, 訂).
    if clean_at and not (clean_at[i - 1] and clean_at[j]) then return m end
    if (l ~= "" and is_word(l .. m)) or (r ~= "" and is_word(m .. r)) then return m end
    if pmi_cohesion(engine, syl, i, j, m) > COHESION_PROTECT then return m end
    return nil
  end
  if ctx_score(f1, l, r) > ctx_score(b1, l, r) + 0.1
      or ctx_score(f2, l, r) > ctx_score(b2, l, r) + 0.1 then
    return nil
  end
  if own_word(m, now) then return m end
  if clean_at and not (clean_at[i - 1] and clean_at[j]) then return m end
  -- A non-word span (e.g. 藥了) whose base LM's first char forms a real word
  -- with the committed left char (不+要了 -> 不要) must not override across it.
  if l ~= "" and not is_word(x) and is_word(l .. chars(m)[1]) then return m end
  local wf = math.max(fetch("c\t" .. k .. "\t" .. m, now)[x] or 0,
                      fetch("p\t" .. k, now)[x] or 0)
  if wf < 1.5 and pmi_cohesion(engine, syl, i, j, m) > COHESION_PROTECT then
    return m
  end
  return nil
end

-- Rewrite text (one character per syllable) with the learned pairs; returns
-- the new text and the pairs used, or nil.
local function rewrite(engine, cand, text, syl, left)
  local cs = chars(text)
  local n = #cs
  if n ~= #syl or not db then return nil end
  -- Fast O(1) pre-check: if no span in this segment has any learned entry,
  -- skip all LevelDB and clean_translator work immediately.
  if known_k then
    local any_known = false
    for i = 1, n do
      for len = math.min(MAX_RUN, n - i + 1), 1, -1 do
        if known_k[table.concat(syl, "", i, i + len - 1)] then any_known = true; break end
      end
      if any_known then break end
    end
    if not any_known then return nil end
  end
  local now = os.time()
  local seg_keys
  local clean_loaded, clean_cs, clean_at = false, nil, nil
  local function get_clean()
    if not clean_loaded then
      clean_loaded = true
      seg_keys = seg_keys or table.concat(syl)
      local ct, at = shared.clean_info(engine, seg_keys)
      if ct then
        local ccs = chars(ct)
        if #ccs == n then clean_cs, clean_at = ccs, at end
      end
    end
    return clean_cs, clean_at
  end
  local gen_loaded, gen_cs = false, nil
  local function get_gen()
    if not gen_loaded then
      gen_loaded = true
      if cand then
        local ok, g = pcall(function() return cand:get_genuine() end)
        if ok and g and g.text then
          local gt = g.text
          local ctx = engine and engine.context
          if (not ctx) or (ctx:get_option("zh_hant_tw") ~= false and not ctx:get_option("zh_hans")) then
            local tw = shared.t2tw()
            if tw then gt = tw:convert(gt) or gt end
          end
          local gcs = chars(gt)
          if #gcs == n then gen_cs = gcs end
        end
      end
    end
    return gen_cs
  end
  local out, used, changed = {}, {}, false
  local i = 1
  while i <= n do
    local hit = false
    for len = math.min(MAX_RUN, n - i + 1), 1, -1 do
      local j = i + len - 1
      local k = table.concat(syl, "", i, j)
      if known_k and not known_k[k] then goto next_len end
      local x = table.concat(cs, "", i, j)
      local l = out[#out] or left
      local r = cs[i + len] or ""
      local r2 = cs[i + len + 1] or ""
      local c = decide(k, x, l, r, r2, now, engine, syl, i, j, get_clean)
      local from_decide = (c ~= nil)
      local kept_multi = false
      if not c then
        c = revert(k, x, l, r, r2, now, engine, syl, i, j, cand, get_clean, get_gen)
        if not c and len >= 2 and db:fetch("r\t" .. k .. "\t" .. x) then
          -- Approved keeping a learned multi-char word: do not fall through
          -- to len = 1 and shred it with a single-char revert.
          kept_multi = true
        end
      end
      if c then
        -- If the pure LM had fused syl[i-1] with syl[i] (e.g. 我根治|豪 -> 我跟|志豪),
        -- re-convert the 1-2 syllables immediately before i now that the boundary is free.
        if from_decide and i > 1 and #out == i - 1 then
          local _, at = get_clean()
          if at and not at[i - 1] then
            local pstart = math.max(1, i - 2)
            local pkeys = table.concat(syl, "", pstart, i - 1)
            local ptext = shared.clean_convert(engine, pkeys)
            local pcs = ptext and chars(ptext) or nil
            if pcs and #pcs == i - pstart then
              for pi = 1, #pcs do out[pstart + pi - 1] = pcs[pi] end
            end
          end
        end
        for _, ch in ipairs(chars(c)) do out[#out + 1] = ch end
        if from_decide then used[#used + 1] = { k, x, c } end
        changed = true
        i = i + len
        hit = true
        break
      elseif kept_multi then
        for idx = i, j do out[#out + 1] = cs[idx] end
        i = i + len
        hit = true
        break
      end
      ::next_len::
    end
    if not hit then
      out[#out + 1] = cs[i]
      i = i + 1
    end
  end
  if not changed then return nil end
  return table.concat(out), used
end

local function learn_pair(k, x, c, l, r, r2, w, now)
  if known_k then known_k[k] = true end
  bump("c\t" .. k .. "\t" .. x, c, w, now)
  local strict = context_only(x, c)
  if not strict and (utf8.len(c) or 0) >= 2 then
    bump("p\t" .. k, c, w, now)
  end
  -- The user chose c for keys k instead of x (asus_typo.lua, and below).
  db:update("r\t" .. k .. "\t" .. c, x)
  local key = "x\t" .. k .. "\t" .. x .. "\t" .. c
  local map = fetch_mut(key, now)
  if strict then
    if l ~= "" or r ~= "" then
      local bk = "B" .. l .. "/" .. r
      map[bk] = (map[bk] or 0) + w
    end
    if not is_grammar_pair(x, c) and r ~= "" and r2 and r2 ~= "" then
      local rk = "R2" .. r .. r2
      map[rk] = (map[rk] or 0) + w
    end
  else
    if l ~= "" then map["L" .. l] = (map["L" .. l] or 0) + w end
    if r ~= "" then map["R" .. r] = (map["R" .. r] or 0) + w end
  end
  store(key, map, now)
end

-- Function characters that should never absorb an adjacent 1-char correction
-- into a 2-char global pair (e.g. 吃+藥了 must keep 藥->要 as 1-char strict,
-- not promote 要了->藥了 globally).
local NO_EXPAND = {}
for ch in ("了的得地嗎呢吧啊呀喔嘛我你妳他她它們很也都就在再不沒是有要會能去來"):gmatch("[%z\1-\127\194-\244][\128-\191]*") do
  NO_EXPAND[ch] = true
end

-- Compare the conversion shown before the user's picks with what was
-- committed, and learn every changed word.
local function learn_corrections(ctx, final, now, picks, forgot_now, left)
  local ls = lstate(ctx)
  local orig = ls.orig
  if not orig or orig.input ~= ctx.input or final == orig.text then return end
  -- Keys picked as Zhuyin (asus_compact.lua; ㄚ for 8␣) are no correction.
  if final:find("\227\132[\133-\175]") then return end
  local syl, starts = syllables(ctx.input)
  if not syl then return end
  local fc, oc = chars(final), chars(orig.text)
  if #fc ~= #syl or #oc ~= #syl then return end
  local index = {}
  for i, off in ipairs(starts) do index[off] = i end  -- byte offset -> syllable
  -- Syllables i..j touch a span forgotten in this input (Shift+BackSpace)?
  local function forgotten(i, j)
    if not forgot_now or forgot_now.input ~= ctx.input then return false end
    for _, f in ipairs(forgot_now.list) do
      if starts[i] < f[2] and starts[j + 1] > f[1] then return true end
    end
    return false
  end
  -- Changed spans: picked segments (merged when adjacent, so a name picked
  -- character by character is one word), and changed runs inside the
  -- automatically converted rest.
  local runs = {}
  local ok, segs = pcall(function() return ctx.composition:toSegmentation():get_segments() end)
  if not ok or not segs then return end
  local prev_pick = false
  for _, seg in ipairs(segs) do
    local a, b = index[seg.start], index[seg._end]
    if not a or not b then return end
    b = b - 1
    local changed = false
    for i = a, b do if fc[i] ~= oc[i] then changed = true end end
    local picked = picks[seg.start .. ":" .. seg._end] or false
    if changed and picked then
      if prev_pick and runs[#runs].b == a - 1 then runs[#runs].b = b
      else runs[#runs + 1] = { a = a, b = b, w = 1 } end
    elseif changed then
      local i = a
      while i <= b do
        if fc[i] ~= oc[i] then
          local j = i
          while j < b and fc[j + 1] ~= oc[j + 1] do j = j + 1 end
          if j > i then runs[#runs + 1] = { a = i, b = j, w = 0.5 } end
          i = j + 1
        else
          i = i + 1
        end
      end
    end
    prev_pick = changed and picked
  end
  -- Undoing something learned earlier counts against it at the length it was
  -- learned (晚→挽 learned from single-character picks, undone by picking 晚上).
  local seen = {}
  for i = 1, #fc do
    for j = i, math.min(#fc, i + MAX_RUN - 1) do
      local o, f = table.concat(oc, "", i, j), table.concat(fc, "", i, j)
      if o ~= f and not forgotten(i, j) then
        local k = table.concat(syl, "", i, j)
        if fetch("c\t" .. k .. "\t" .. f, now)[o] then
          learn_pair(k, o, f, fc[i - 1] or left, fc[j + 1] or "", fc[j + 2] or "", 1, now)
          seen[k .. "\t" .. o] = true
        end
      end
    end
  end
  for _, run in ipairs(runs) do
    local function emit(i, j)
      local k, o = table.concat(syl, "", i, j), table.concat(oc, "", i, j)
      if seen[k .. "\t" .. o] then return end
      seen[k .. "\t" .. o] = true
      -- (The conversion shown after a forget is no correction; a pick is.)
      if run.w < 1 and forgotten(i, j) then return end
      learn_pair(k, o, table.concat(fc, "", i, j), fc[i - 1] or left, fc[j + 1] or "", fc[j + 2] or "", run.w, now)
    end
    if run.a == run.b then
      emit(run.a, run.b)
      -- If a single-character correction sits inside a 2-char content word of
      -- orig or final (e.g. 自豪 -> 志豪, 遞回 -> 遞迴), also learn the 2-char
      -- pair so it generalizes to other homophone splits (治豪 -> 志豪, 地回 -> 遞迴).
      -- Never expand across grammatical particles (要+了 -> 藥了 stays 1-char strict).
      if not is_grammar_pair(oc[run.a], fc[run.a]) then
        if run.a < #fc and fc[run.a + 1] == oc[run.a + 1] and not NO_EXPAND[fc[run.a + 1]]
            and (is_word(oc[run.a] .. oc[run.a + 1]) or is_word(fc[run.a] .. fc[run.a + 1])) then
          emit(run.a, run.a + 1)
        elseif run.a > 1 and fc[run.a - 1] == oc[run.a - 1] and not NO_EXPAND[fc[run.a - 1]]
            and (is_word(oc[run.a - 1] .. oc[run.a]) or is_word(fc[run.a - 1] .. fc[run.a])) then
          emit(run.a - 1, run.a)
        end
      end
    else
      for i = run.a, run.b do
        for j = i + 1, math.min(run.b, i + MAX_PAIR - 1) do
          local diff = false
          for p = i, j do if fc[p] ~= oc[p] then diff = true end end
          if diff then emit(i, j) end
        end
      end
      local n = run.b - run.a + 1
      if n > MAX_PAIR and n <= MAX_RUN then emit(run.a, run.b) end
    end
  end
  if next(seen) ~= nil then shared.invalidate_caches(ctx) end
end

-- English --------------------------------------------------------------------
local function learn_english(word, w, now)
  local key = word:lower()
  bump("e\t" .. key, word, w, now, 1)
  local cur = fetch("e\t" .. key, now)[word]
  if cur then en_words[key] = { word = word, w = cur } end
end

-- Next words -----------------------------------------------------------------
local function learn_next(prev, word, w, now)
  local n = utf8.len(word)
  if n < 2 or n > 4 then return end
  bump("n\t" .. prev, word, w, now, KEEP_NEXT)
  -- A longer word may hide the pair the user will see: 打電話 = 打 + 電話.
  if n >= 3 then
    local cs = chars(word)
    for p = 1, n - 2 do
      local a, b = table.concat(cs, "", 1, p), table.concat(cs, "", p + 1)
      if is_word(a) and is_word(b) then
        bump("n\t" .. a, b, w, now, KEEP_NEXT)
        break
      end
    end
  end
end

-- Committed text as left context --------------------------------------------
-- The last Chinese character committed is the left neighbour of the next
-- composition (他跑 + ㄉㄜ˙ㄏㄣˇㄎㄨㄞˋ: 得很快 after 跑, not 的很快 after any start),
-- both for learning corrections and for applying them. In memory only, one
-- for all sessions (librime-lua runs one Lua state per process). Forgotten
--   * when a commit does not end in a Chinese character (。, English, digits);
--   * on a key that may put something else before the caret: with nothing
--     typed, anything but a plain Zhuyin key (Space, Enter, BackSpace, the
--     arrows, punctuation, Ctrl/Alt shortcuts); while composing, keys that
--     can commit more than the composition (numpad, Tab, Shift+punctuation,
--     Ctrl/Alt shortcuts); everything in English mode (ascii_mode);
--   * when the next composition starts more than CONTEXT_PAUSE seconds after
--     the commit: a mouse click elsewhere or a switch to another window is
--     invisible here, and continuing the same sentence rarely takes longer.
-- The context is taken when a composition starts and kept until it is
-- committed. An accepted prediction or autocompletion (asus_predict.lua,
-- committed past the context) is reported through committed().
local CONTEXT_PAUSE = 10   -- seconds

local function note_commit(text, ctx)
  local ls = lstate(ctx)
  local cs = chars(text or "")
  local ch = cs[#cs] or ""
  ls.last_char = is_cjk_text(ch) and ch or ""
  if ls.last_char ~= "" then
    local tail = {}
    for i = math.max(1, #cs - 3), #cs do
      if is_cjk_text(cs[i]) then tail[#tail + 1] = cs[i] else tail = {} end
    end
    ls.last_text = table.concat(tail)
  else
    ls.last_text = ""
  end
  ls.last_time = os.time()
end

local XK_Tab = 0xff09
local function note_key(key, ctx)
  local code = key.keycode
  if code >= 0xffe1 and code <= 0xffee then return end  -- a modifier alone
  local ls = lstate(ctx)
  local shortcut = (key:ctrl() or key:alt()) and code ~= XK_Delete
  local char = code >= 0x20 and code < 0x7f and string.char(code) or nil
  local clean
  if ctx.input == "" then  -- (this key may start the next composition)
    clean = not shortcut and not key:shift() and char ~= nil and char:match("^[%w%-;,./]$") ~= nil
            and not ctx:get_option("ascii_mode")
    local within = clean and (os.time() - ls.last_time <= CONTEXT_PAUSE)
    ls.comp_left = within and ls.last_char or ""
    ls.comp_prefix = within and ls.last_text or ""
  elseif ctx:get_option("ascii_mode") then
    clean = false
  else
    clean = not shortcut and code ~= XK_Tab
            and not (code >= 0xff80 and code <= 0xffbd)  -- numpad
            and not (key:shift() and char and not char:match("^%a$"))  -- punctuation
  end
  ls.key_clean = clean
  if not clean then ls.last_char, ls.last_text = "", "" end
end

-- Processor ------------------------------------------------------------------
local processor = {}

function processor.init(env)
  shared.retain(env)
  open(env.engine.schema.config)
  env.prev_word = nil
  env.picks = {}  -- "start:end" of segments the user picked a candidate for
  env.num_picks = {}  -- the same, "1" / "0": the number or the Chinese reading was picked
  if not enabled then return end
  local ctx = env.engine.context
  env.update_conn = ctx.update_notifier:connect(function(c)
    local ls = lstate(c)
    if c.input == "" and not ls.holding then env.picks, env.num_picks = {}, {} end
  end)
  env.commit_conn = ctx.commit_notifier:connect(function(c)
    local ls = lstate(c)
    local picks, num_picks = env.picks, env.num_picks
    env.picks, env.num_picks = {}, {}
    local forgot_now = ls.forgot
    ls.forgot = nil
    local text = c:get_commit_text() or ""
    -- This composition's left context; this commit is the next one's.
    local left = committed_context and ls.comp_left or ""
    note_commit(ls.key_clean and text or "", c)
    if not db then return end
    local now = os.time()
    local input = c.input
    for e in text:gmatch("[%w._%%+%-]+@[%w.%-]+") do
      learn_email((e:gsub("%.+$", "")), 1)  -- (a full stop after it is not part of it)
    end
    -- English mode (asus_english.lua): nothing but email addresses.
    if c:get_option("ascii_mode") then
      env.prev_word = nil
      return
    end
    -- Raw letters committed as typed (Ctrl+Enter / Shift+Enter).
    if text == input and #input >= 3 and input:match("^%a[%a%-]*$") then
      learn_english(input, 1, now)
      env.prev_word = nil
      return
    end
    -- English words committed inline.
    local ok, segs = pcall(function() return c.composition:toSegmentation():get_segments() end)
    if ok and segs then
      for _, seg in ipairs(segs) do
        local cand = seg:get_selected_candidate()
        -- (A word corrected on Space carries that space, asus_keys.lua.)
        local word = cand and cand.type == "english" and cand.text:match("^(.-)%s*$")
        if word and #word >= 3 then
          learn_english(word, 0.5, now)
        end
      end
    end
    -- The word picked right after a number ("q" entries; corrections are
    -- only learned in inputs that are Chinese throughout). Told by the text
    -- in front of the segment, not by segment tags: with the list opened at
    -- the editing cursor everything before it is one locked segment.
    if ok and segs then
      local prefix = ""
      for _, seg in ipairs(segs) do
        local cand = seg:get_selected_candidate()
        local head = prefix:match("^(.-)[%d.]+$")
        if head and cand and picks[seg.start .. ":" .. seg._end] and is_cjk_text(cand.text) then
          local first
          local keys = input:sub(seg.start + 1, seg._end)
          for len = math.min(5, #keys), 1, -1 do
            if zy.toned[keys:sub(1, len)] then first = keys:sub(1, len); break end
          end
          local left = chars(head)
          left = left[#left] or ""
          if not is_cjk_text(left) then left = "" end
          if first then db:update("q\t" .. left .. "\t" .. first, chars(cand.text)[1]) end
        end
        -- Number or Chinese for a digit key that is both (asus_lang.lua,
        -- "d" entries): the reading picked, when both were on offer.
        local choice = num_picks[seg.start .. ":" .. seg._end]
        if cand and choice then
          local key = require("asus_lang").choice_key(input, seg.start, input:sub(seg.start + 1, seg._end))
          if key then db:update("d\t" .. key, choice) end
        end
        prefix = prefix .. (cand and cand.text or "")
      end
    end
    learn_corrections(c, text, now, picks, forgot_now, left)
    local words = words_of(text)
    if words then
      -- Every 2-4 character piece counts as typed by the user (word lists
      -- split some words: 關停 = 關 + 停).
      local cs = chars(text)
      local seen = {}
      for i = 1, #cs do
        for j = i + 1, math.min(#cs, i + 3) do
          local w = table.concat(cs, "", i, j)
          if not seen[w] then seen[w] = true; bump("w\t" .. w, "n", 1, now) end
        end
      end
    end
    if words then
      local prev = env.prev_word
      for _, w in ipairs(words) do
        if prev then learn_next(prev, w, 1, now) end
        prev = w
      end
      env.prev_word = prev
    else
      env.prev_word = nil
    end
  end)
end

function processor.fini(env)
  if env.commit_conn then env.commit_conn:disconnect() end
  if env.update_conn then env.update_conn:disconnect() end
  shared.release(env)
end

-- Forget everything learned that produced `text`.
local function forget_chosen(text, now)
  for _, prefix in ipairs({ "c\t", "p\t", "x\t" }) do
    local q = db:query(prefix)
    local edits = {}
    if q then
      for k, v in q:iter() do
        if k:sub(1, 2) ~= prefix then break end
        if prefix == "c\t" or prefix == "p\t" then
          local map = parse(v, now, true)
          if map[text] then
            map[text] = nil
            edits[#edits + 1] = { k, map, text }
          end
        elseif k:sub(-#text - 1) == "\t" .. text then
          edits[#edits + 1] = { k, {} }
        end
      end
    end
    q = nil
    collectgarbage()  -- release the LevelDB iterator before writing
    for _, e in ipairs(edits) do
      store(e[1], e[2], now)
      sync.forgot(e[1], e[3])  -- (other devices: lua/asus_sync.lua)
    end
  end
end

local function forget_pair(k, x, c, now)
  db:erase("r\t" .. k .. "\t" .. c)
  local key = "c\t" .. k .. "\t" .. x
  local map = fetch_mut(key, now)
  map[c] = nil
  store(key, map, now)
  local pkey = "p\t" .. k
  local pmap = fetch_mut(pkey, now)
  if pmap[c] then
    pmap[c] = nil
    store(pkey, pmap, now)
    sync.forgot(pkey, c)
  end
  db:erase("x\t" .. k .. "\t" .. x .. "\t" .. c)
  sync.forgot("r\t" .. k .. "\t" .. c)
  sync.forgot(key, c)
  sync.forgot("x\t" .. k .. "\t" .. x .. "\t" .. c)
end

-- Shift+BackSpace (asus_edit.lua): forget the corrections that produced the
-- text of each span {s=, e=, text=} (key offsets in input). Looked up by the
-- span's keys: one prefix query ("c\t<keys>\t") and one fetch ("r") each.
-- Returns the spans where something was learned (now forgotten).
local function forget_spans(input, spans, ctx)
  if not enabled or not db then return {} end
  local now = os.time()
  local found, edits, queried = {}, {}, false
  for _, sp in ipairs(spans) do
    local syl = syllables(input:sub(sp.s + 1, sp.e))
    if syl and is_cjk_text(sp.text) and utf8.len(sp.text) == #syl then
      local k = input:sub(sp.s + 1, sp.e)
      local prefix = "c\t" .. k .. "\t"
      local xs = {}
      local q = db:query(prefix)
      if q then
        queried = true
        for key, v in q:iter() do
          if key:sub(1, #prefix) ~= prefix then break end
          local x = key:sub(#prefix + 1)
          if x ~= sp.text and parse(v, now, false)[sp.text] then xs[#xs + 1] = x end
        end
      end
      q = nil
      -- (The reverse entry alone, or key-fallback p: chosen once, the pair has faded since.)
      if #xs > 0 or db:fetch("r\t" .. k .. "\t" .. sp.text) or fetch("p\t" .. k, now)[sp.text] then
        found[#found + 1] = sp
        edits[#edits + 1] = { k, sp.text, xs }
      end
    end
  end
  if queried then collectgarbage() end  -- always release LevelDB iterators even on 0 edits
  if #edits == 0 then return found end
  for _, e in ipairs(edits) do
    for _, x in ipairs(e[3]) do forget_pair(e[1], x, e[2], now) end
    local pkey = "p\t" .. e[1]
    local pmap = fetch_mut(pkey, now)
    if pmap[e[2]] then
      pmap[e[2]] = nil
      store(pkey, pmap, now)
      sync.forgot(pkey, e[2])
    end
    db:erase("r\t" .. e[1] .. "\t" .. e[2])
    sync.forgot("r\t" .. e[1] .. "\t" .. e[2])
  end
  local ls = lstate(ctx)
  ls.forgot = (ls.forgot and ls.forgot.input == input) and ls.forgot or { input = input, list = {} }
  for _, sp in ipairs(found) do ls.forgot.list[#ls.forgot.list + 1] = { sp.s, sp.e } end
  if ls.applied and ls.applied.input == input then ls.applied = nil end
  shared.invalidate_caches(ctx)
  return found
end

-- Delete Rime's own user phrase `text` for `keys` (what Shift+Delete does
-- for the highlighted candidate). env: the caller's, which keeps a Memory of
-- the schema's dictionary for it.
local function forget_user_phrase(env, keys, text)
  if not enabled or not db then return false end
  local tr = shared.translator(env.engine)
  local tw_cc = shared.t2tw()
  if env.forget_mem == nil then
    local ok2, mem = pcall(function() return Memory(env.engine, env.engine.schema, "translator") end)
    env.forget_mem = ok2 and mem or false
  end
  if not tr or not env.forget_mem then return false end
  local seg = Segment(0, #keys)
  seg.tags = Set({ "abc" })
  local t = tr:query(keys, seg)
  if not t then return false end
  local done, n = false, 0
  for c in t:iter() do
    n = n + 1
    if n > 60 then break end
    if c._end == #keys and c.type == "user_phrase" then
      local tw = tw_cc and tw_cc:convert(c.text) or c.text
      if c.text == text or tw == text then
        local ok, ph = pcall(function() return c:get_genuine():to_phrase() end)
        if ok and ph then
          local ok2 = pcall(function() env.forget_mem:update_userdict(ph.entry, -1, "") end)
          done = done or ok2
        end
      end
    end
  end
  return done
end

-- Remember which segment the user is about to pick a candidate for. Done
-- here, before asus_keys selects it: by the time select_notifier reaches Lua,
-- the engine has already moved on to the next segment (or committed).
local function note_pick(key, env)
  local ctx = env.engine.context
  if key.modifier ~= 0 or not ctx:get_option(EXPANDED) then return end
  local code = key.keycode
  local seg = ctx.composition:back()
  if not seg or not seg.menu then return end
  local index
  if code >= 0x31 and code <= 0x39 then  -- 1-9 on the current page
    local page_size = env.engine.schema.page_size
    index = seg.selected_index - seg.selected_index % page_size + (code - 0x31)
  elseif code >= 0xffb1 and code <= 0xffb9 then  -- numpad 1-9
    local page_size = env.engine.schema.page_size
    index = seg.selected_index - seg.selected_index % page_size + (code - 0xffb1)
  elseif code == XK_space or code == XK_Return or code == XK_KP_Enter then
    index = seg.selected_index
  else
    return
  end
  local cand = seg:get_candidate_at(index)
  if cand and cand.type == "quick" then return end  -- a date or number form (asus_quick.lua)
  if cand and cand.type == "zhuyin" then return end  -- the keys as Zhuyin (asus_compact.lua)
  if cand and cand.type ~= "sentence" then
    env.picks[seg.start .. ":" .. cand._end] = true
  end
  -- Number or Chinese for a digit key that is both (asus_lang.lua): which
  -- of the two readings on offer is being picked.
  local mark = require("asus_lang").NUMBER_MARK
  if cand and cand.comment:find(mark, 1, true) then
    env.num_picks[seg.start .. ":" .. cand._end] = "1"
  elseif cand and not cand.text:match("%d") then
    -- The number reading was what the segment showed (first in the list;
    -- at the editing cursor asus_edit.lua lists it as the current text,
    -- without the mark) and something without the digit is picked.
    local top = seg:get_candidate_at(0)
    if index > 0 and top and top.text:match("%d") then
      env.num_picks[seg.start .. ":" .. cand._end] = "0"
    end
  end
end

function processor.func(key, env)
  if not enabled or not db or key:release() then return kNoop end
  local ctx = env.engine.context
  sync.tick(ctx:is_composing())  -- (never blocks while composing)
  note_key(key, ctx)
  if key.keycode ~= XK_Delete or not (key:shift() or key:ctrl()) or key:alt() then
    note_pick(key, env)
    return kNoop
  end
  if not ctx:is_composing() then return kNoop end
  local seg = ctx.composition:back()
  if not seg then return kNoop end
  local now = os.time()
  if seg:has_tag("prediction") then
    local cand = seg:get_candidate_at(seg.selected_index)
    local word = cand and cand.comment or ""
    if word ~= "" then
      db:update("b\t" .. word, "1")  -- never predict it again
      ctx:clear()
    end
    return kAccepted
  end
  local cand = ctx:get_selected_candidate()
  if not cand then return kAccepted end
  if cand.type == "email" or (cand.type == "english" and is_email(cand.text)) then
    forget_email(cand.text)
    ctx:refresh_non_confirmed_composition()
    return kAccepted
  end
  local ls = lstate(ctx)
  if cand.type == "english" then
    local k = cand.text:lower()
    db:erase("e\t" .. k)
    sync.forgot("e\t" .. k)
    en_words[k] = nil
  elseif ls.applied and ls.applied.input == ctx.input and seg.start == 0
      and (seg.selected_index == 0 or (not ctx:get_option(EXPANDED) and seg.selected_index == 1)) then
    -- The top conversion was rewritten: undo those rewrites (row 1 in raw_keys mode).
    for _, p in ipairs(ls.applied.list) do forget_pair(p[1], p[2], p[3], now) end
    ls.applied = nil
  else
    forget_chosen(cand.text, now)
  end
  ctx:delete_current_selection()  -- Rime's own user phrase, if any
  shared.invalidate_caches(ctx)
  ctx:refresh_non_confirmed_composition()
  return kAccepted
end

-- Filter ---------------------------------------------------------------------
local function filter(input, env)
  local ctx = env.engine.context
  if not enabled or not db or (ctx:get_property("asus_edit") or "") ~= "" then
    for cand in input:iter() do yield(cand) end
    return
  end
  local comp = ctx.composition
  local seg = (not comp:empty()) and comp:back() or nil
  local ls = lstate(ctx)
  local first, top = true, nil
  for cand in input:iter() do
    if first then
      first = false
      local out = cand
      if seg and cand.start == seg.start and cand._end == seg._end then
        local syl = syllables(ctx.input:sub(seg.start + 1, seg._end))
        if syl then
          -- (At the start: the character committed right before.)
          local left = (seg.start == 0 and committed_context) and ls.comp_left or ""
          if seg.start > 0 then  -- last character of the segments before
            local ok, segs = pcall(function() return comp:toSegmentation():get_segments() end)
            for _, s in ipairs(ok and segs or {}) do
              local c = s._end <= seg.start and s:get_selected_candidate()
              if c and c.text ~= "" then
                local cs = chars(c.text)
                left = cs[#cs]
              end
            end
          end
          local text, used = rewrite(env.engine, cand, cand.text, syl, left)
          if text then
            local mark = (#used > 0 and cand.comment == "") and "學" or cand.comment
            out = ShadowCandidate(cand, cand.type, text, mark)
            top = text
            if seg.start == 0 then
              ls.applied = (#used > 0) and { input = ctx.input, list = used } or nil
            end
          elseif seg.start == 0 then
            ls.applied = nil
          end
        end
        if seg.start == 0 and seg._end == #ctx.input and not ls.holding then
          ls.orig = { input = ctx.input, text = out.text }
        end
      end
      yield(out)
      -- Keep the unrewritten conversion one pick away.
      if out ~= cand then yield(cand) end
    elseif cand.text ~= top then
      yield(cand)
    end
  end
end

-- API for asus_predict.lua / asus_lang.lua -------------------------------------
-- Learned next words for committed text (best first, at most limit).
local function predict(text, limit, min_len)
  if not enabled or not db then return {} end
  min_len = min_len or 1
  local now = os.time()
  local cps = {}
  for _, cp in utf8.codes(text) do cps[#cps + 1] = cp end
  local scored, seen = {}, {}
  for len = math.min(4, #cps), min_len, -1 do
    local prev = utf8.char(table.unpack(cps, #cps - len + 1, #cps))
    for w, weight in pairs(fetch("n\t" .. prev, now)) do
      if weight >= NEXT_SHOW and not seen[w] and not db:fetch("b\t" .. w) then
        seen[w] = true
        scored[#scored + 1] = { w, weight + len }  -- longer context first
      end
    end
  end
  table.sort(scored, function(a, b) return a[2] > b[2] end)
  local out = {}
  for i = 1, math.min(limit, #scored) do out[i] = scored[i][1] end
  return out
end

local function banned(word)
  return enabled and db and db:fetch("b\t" .. word) ~= nil or false
end

-- A prediction or autocompletion was accepted after `text`.
local function accepted(text, word)
  if not enabled or not db then return end
  local words = words_of(text)
  if words and #words > 0 then learn_next(words[#words], word, 2, os.time()) end
end

-- Learned English word for a lower-case key: {word=, rank=0} or nil.
local function english(key)
  if not enabled or not en_words then return nil end
  local e = en_words[key]
  if e and e.w >= EN_SHOW then return { word = e.word, rank = 0 } end
  return nil
end

-- Best learned completion for a typed lower-case prefix (>= 3 letters).
local function complete_english(prefix)
  if not enabled or not en_words or #prefix < 3 then return nil end
  local best
  for k, e in pairs(en_words) do
    if e.w >= EN_SHOW and #k > #prefix and k:sub(1, #prefix) == prefix
        and (not best or e.w > best.w) then
      best = e
    end
  end
  return best and { word = best.word, rank = 0 } or nil
end

-- The character the user picked for syllable keys right after a number that
-- follows the character left ("" at the start), or nil.
local function after_number(left, keys)
  if not enabled or not db then return nil end
  local v = db:fetch("q\t" .. left .. "\t" .. keys)
  return (v and v ~= "") and v or nil
end

-- "1" (number) or "0" (Chinese): what the user picked for a syllable whose
-- first key is a digit and a Zhuyin initial (key: asus_lang.choice_key).
local function number_choice(key)
  if not enabled or not db or not key then return nil end
  local v = db:fetch("d\t" .. key)
  return (v == "1" or v == "0") and v or nil
end

-- Has the user ever picked `text` for `keys`? (Such text is never treated
-- as a typo by asus_typo.lua.)
local function chosen(keys, text)
  if not enabled or not db then return false end
  if known_k and not known_k[keys] then return false end
  return db:fetch("r\t" .. keys .. "\t" .. text) ~= nil
end

return { processor = processor, filter = filter, predict = predict, banned = banned, chosen = chosen,
         after_number = after_number, number_choice = number_choice,
         accepted = accepted, english = english, complete_english = complete_english,
         syllables = syllables, is_email = is_email, learn_email = learn_email,
         emails_for = emails_for, forget_email = forget_email, committed = note_commit,
         forget_spans = forget_spans, forget_user_phrase = forget_user_phrase, MAX_RUN = MAX_RUN,
         words_of = words_of,
         committed_prefix = function(ctx) local ls = lstate(ctx); return committed_context and ls.comp_prefix or "" end,
         db = function() return raw_db end,  -- (tests)
         hold = function(on, ctx) lstate(ctx).holding = on and true or false end,
         open = function(config) open(config) end }
