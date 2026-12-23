-- asus_shared.lua
-- Shared per-session helper translator, bounded LM caches, process-wide OpenCC
-- instances, and per-session state for all DaoHui Lua components.
--
-- Why this exists:
--   1. Previously 6 Lua components each eagerly created their own
--      Component.Translator(..., "script_translator@translator") and
--      Opencc("t2tw.json") in init(), causing librime to load terra_pinyin.asus
--      and the 410 MB octagram 7 times per session start (1.1-2.1 s).
--      Now at most ONE helper script_translator is created LAZILY per session
--      only when first queried, and OpenCC dictionaries (t2tw, asus_seg) are
--      opened once per process.
--   2. Window weights and conversions are shared across asus_typo, asus_lang
--      and asus_edit in small two-generation tables (bounded size keeps
--      librime-lua's per-call GC fast and avoids sudden full-cache wipes),
--      kept only for the CACHED_SESSIONS most recently used sessions.
--   3. Per-session state (learn orig/applied/forgot/comp_left, edit busy, etc.)
--      is keyed by a session id property on Context instead of Lua module
--      locals, preventing concurrent apps in DaoHuiServer from clobbering each
--      other's state.

local M = {}

local SID_PROP = "_asus_sid"
local WEIGHT_GEN_MAX = 1200
local CONV_GEN_MAX = 400
local TYPO_GEN_MAX = 800
local MAX_SESSIONS = 64
-- Sessions whose LM caches are kept. The server keeps one session per
-- application window it has seen (15 to 143 at once on this computer,
-- 2026-12-04..10) and librime-lua walks the whole Lua heap at least once per
-- key: caches of sessions nobody types in made every key slower. The caches
-- of the least recently used session go when another one starts caching.
local CACHED_SESSIONS = 4

-- Process-wide OpenCC instances (immutable, read-only).
local t2tw_cc
local seg_cc
local db_epoch = 0

function M.db_epoch()
  return db_epoch
end

function M.bump_epoch()
  db_epoch = db_epoch + 1
end

-- Opens opencc/<name>; false if it cannot. OpenCC 1.4 (librime 1.19) reads a
-- table at the first lookup, not when it is opened: the first key that needed
-- asus_en_fix waited 455 ms. So look something up here, while a session
-- starts (the callers are init functions).
function M.open_cc(name)
  local ok, cc = pcall(Opencc, name)
  if not (ok and cc) then return false end
  pcall(cc.convert_word, cc, "a")
  return cc
end

function M.t2tw()
  if t2tw_cc == nil then t2tw_cc = M.open_cc("t2tw.json") end
  return t2tw_cc or nil
end

function M.seg_cc()
  if seg_cc == nil then seg_cc = M.open_cc("asus_seg.json") end
  return seg_cc or nil
end

-- Zero-closure pcall helpers (avoid allocating two closures per LM query).
local function get_phrase(g) return g:to_phrase() end
local function get_sentence(g) return g:to_sentence() end

-- Per-session registry keyed by ctx:get_property(SID_PROP).
local sessions = {}
local session_order = {}
local next_sid = 0

-- Empty LM caches (two generations each) on st.
local function clear_caches(st)
  -- (user-dict aware translator)
  st.w_cur, st.w_prev, st.w_n = {}, {}, 0
  st.c_cur, st.c_prev, st.c_n = {}, {}, 0
  -- (window-level typo corrections; also cleared on commit or learn change)
  st.tw_cur, st.tw_prev, st.tw_n = {}, {}, 0
  -- (clean, user-dict-free translator: never invalidated by commits)
  st.cw_cur, st.cw_prev, st.cw_n = {}, {}, 0
  st.cc_cur, st.cc_prev, st.cc_n = {}, {}, 0
end

-- Sessions holding cache entries, by last use (see CACHED_SESSIONS).
local cached = {}  -- sid -> tick of last cache write
local cache_tick = 0

-- Before st adds a cache entry: st is the most recent; when that makes more
-- than CACHED_SESSIONS sessions with caches, the least recent loses its.
local function cache_writer(st)
  cache_tick = cache_tick + 1
  local fresh = cached[st.id] == nil
  cached[st.id] = cache_tick
  if not fresh then return end
  local n, oldest, oldest_tick = 0, nil, math.huge
  for sid, tick in pairs(cached) do
    n = n + 1
    if tick < oldest_tick then oldest, oldest_tick = sid, tick end
  end
  if n > CACHED_SESSIONS and oldest then
    cached[oldest] = nil
    local old = sessions[oldest]
    if old then clear_caches(old) end
  end
end

local function new_session(sid, ctx)
  local st = {
    id = sid,
    refs = 0,
    tr = nil,        -- lazy script_translator@translator
    clean_tr = nil,  -- lazy script_translator@clean_translator
    -- (LM caches: clear_caches)
    -- Cached per-session data.
    shortcuts = nil,
    commit_gen = 0,
    -- Per-session mutable states (previously module-level globals).
    learn = {
      orig = nil,
      applied = nil,
      forgot = nil,
      holding = false,
      last_char = "",
      last_text = "",
      last_time = 0,
      comp_left = "",
      comp_prefix = "",
      key_clean = true,
    },
    edit_busy = false,
    tab_busy = false,
  }
  clear_caches(st)
  sessions[sid] = st
  session_order[#session_order + 1] = sid
  -- Evict stale unreferenced entries if sessions ever grow unexpectedly.
  while #session_order > MAX_SESSIONS do
    local old_id = table.remove(session_order, 1)
    local old = sessions[old_id]
    if old and old.refs <= 0 then
      if old.commit_conn then old.commit_conn:disconnect() end
      sessions[old_id] = nil
      cached[old_id] = nil
    end
  end
  return st
end

function M.session(ctx)
  if not ctx then return nil end
  local sid = ctx:get_property(SID_PROP)
  if sid and sid ~= "" and sessions[sid] then
    return sessions[sid]
  end
  next_sid = next_sid + 1
  sid = tostring(next_sid)
  ctx:set_property(SID_PROP, sid)
  return new_session(sid, ctx)
end

function M.retain(env)
  local ctx = env and env.engine and env.engine.context
  local st = M.session(ctx)
  if st then
    st.refs = st.refs + 1
    env._asus_sid = st.id
  end
  return st
end

function M.release(env)
  local sid = env and env._asus_sid
  if not sid then return end
  env._asus_sid = nil
  local st = sessions[sid]
  if not st then return end
  st.refs = st.refs - 1
  if st.refs <= 0 then
    if st.commit_conn then
      st.commit_conn:disconnect()
      st.commit_conn = nil
    end
    st.tr = nil
    st.clean_tr = nil
    sessions[sid] = nil
    cached[sid] = nil
  end
end

function M.invalidate_caches(ctx)
  db_epoch = db_epoch + 1
  local st = M.session(ctx)
  if not st then return end
  st.commit_gen = st.commit_gen + 1
  st.w_cur, st.w_prev, st.w_n = {}, {}, 0
  st.c_cur, st.c_prev, st.c_n = {}, {}, 0
  st.tw_cur, st.tw_prev, st.tw_n = {}, {}, 0
end

-- Lazily create the single shared script_translator for this session.
function M.translator(engine)
  local st = M.session(engine and engine.context)
  if not st then return nil end
  if st.tr == nil then
    local ok, tr = pcall(function()
      return Component.Translator(engine, "", "script_translator@translator")
    end)
    st.tr = ok and tr or false
  end
  return st.tr or nil
end

-- Lazily create a user-dict-free script_translator (clean_translator in schema)
-- for pure language-model scoring/arbitration.
function M.clean_translator(engine)
  local st = M.session(engine and engine.context)
  if not st then return nil end
  if st.clean_tr == nil then
    local cfg = engine.schema and engine.schema.config
    if cfg and cfg:get_string("clean_translator/dictionary") then
      local ok, tr = pcall(function()
        return Component.Translator(engine, "", "script_translator@clean_translator")
      end)
      st.clean_tr = ok and tr or false
    else
      st.clean_tr = false
    end
  end
  return st.clean_tr or nil
end

-- The shortcuts map (read-only), one for the whole process while
-- shortcuts.txt stays the same: every session used to keep its own copy on
-- the Lua heap that librime-lua walks at every key. Per session only a
-- reference (avoids reading shortcuts.txt twice for one session).
local shortcuts_map, shortcuts_text = nil, nil

function M.shortcuts(ctx)
  local st = M.session(ctx)
  if st and st.shortcuts ~= nil then return st.shortcuts end
  local path = rime_api.get_user_data_dir() .. "/shortcuts.txt"
  local f = io.open(path, "rb")
  local text = f and f:read("a") or ""
  if f then f:close() end
  if shortcuts_map == nil or text ~= shortcuts_text then
    shortcuts_map, shortcuts_text = require("asus_shortcuts").load(path), text
  end
  if st then st.shortcuts = shortcuts_map end
  return shortcuts_map
end

local function query_weight(tr, keys)
  local w = false
  local n = 1
  local seg = Segment(0, #keys)
  seg.tags = Set({ "abc" })
  local t = tr:query(keys, seg)
  if t then
    for c in t:iter() do
      if c._end == #keys then
        local g = c:get_genuine()
        local ok, ph = pcall(get_phrase, g)
        if ok and ph then w = ph.weight end
        local ok2, sen = pcall(get_sentence, g)
        if ok2 and sen then n = #sen.entrys end
      end
      break
    end
  end
  return w, n
end

-- Shared cached log-weight and word count for `keys`.
function M.weight(engine, keys)
  local st = M.session(engine and engine.context)
  if not st then return nil, 1 end
  local hit = st.w_cur[keys]
  if hit ~= nil then return hit[1] or nil, hit[2] end
  hit = st.w_prev[keys]
  if hit ~= nil then return hit[1] or nil, hit[2] end
  local tr = M.translator(engine)
  if not tr then return nil, 1 end
  local w, n = query_weight(tr, keys)
  cache_writer(st)
  if st.w_n >= WEIGHT_GEN_MAX then
    st.w_prev, st.w_cur, st.w_n = st.w_cur, {}, 0
  end
  st.w_cur[keys] = { w, n }
  st.w_n = st.w_n + 1
  return w or nil, n
end

-- Pure-LM (user-dict-free) log-weight and word count.
function M.clean_weight(engine, keys)
  local st = M.session(engine and engine.context)
  if not st then return nil, 1 end
  local hit = st.cw_cur[keys]
  if hit ~= nil then return hit[1] or nil, hit[2] end
  hit = st.cw_prev[keys]
  if hit ~= nil then return hit[1] or nil, hit[2] end
  local tr = M.clean_translator(engine)
  if not tr then return nil, 1 end
  local w, n = query_weight(tr, keys)
  cache_writer(st)
  if st.cw_n >= WEIGHT_GEN_MAX then
    st.cw_prev, st.cw_cur, st.cw_n = st.cw_cur, {}, 0
  end
  st.cw_cur[keys] = { w, n }
  st.cw_n = st.cw_n + 1
  return w or nil, n
end

local function query_convert(tr, keys, apply_tw, boundaries)
  local text, at = false, nil
  local seg = Segment(0, #keys)
  seg.tags = Set({ "abc" })
  local t = tr:query(keys, seg)
  if t then
    for c in t:iter() do
      if c._end == #keys then
        text = c.text
        -- Reading entrys materializes a Lua table. Only clean_info uses it.
        if boundaries then
          local ok, sen = pcall(get_sentence, c:get_genuine())
          local entries = ok and sen and sen.entrys
          if entries then
            at = { [0] = true }
            local pos = 0
            for _, e in ipairs(entries) do
              pos = pos + (utf8.len(e.text) or 0)
              at[pos] = true
            end
          end
        end
      end
      break
    end
  end
  if text and apply_tw then
    local tw = M.t2tw()
    if tw then text = tw:convert(text) or text end
  end
  return text, at
end

-- Shared cached conversion for `keys`. Applies t2tw only when apply_tw is true
-- (pass ctx:get_option("zh_hant_tw") or true when Taiwan forms are wanted).
function M.convert(engine, keys, apply_tw)
  if not keys or keys == "" then return nil end
  local ctx = engine and engine.context
  local st = M.session(ctx)
  if not st then return nil end
  if apply_tw == nil then
    apply_tw = (not ctx) or (ctx:get_option("zh_hant_tw") ~= false and not ctx:get_option("zh_hans"))
  end
  local ckey = (apply_tw and "1\t" or "0\t") .. keys
  local hit = st.c_cur[ckey]
  if hit ~= nil then return hit or nil end
  hit = st.c_prev[ckey]
  if hit ~= nil then return hit or nil end
  local tr = M.translator(engine)
  if not tr then return nil end
  local text = query_convert(tr, keys, apply_tw)
  cache_writer(st)
  if st.c_n >= CONV_GEN_MAX then
    st.c_prev, st.c_cur, st.c_n = st.c_cur, {}, 0
  end
  st.c_cur[ckey] = text
  st.c_n = st.c_n + 1
  return text or nil
end

-- Pure-LM (user-dict-free) conversion and word boundaries for `keys`
-- (nil if clean_translator is not configured).
function M.clean_info(engine, keys, apply_tw)
  if not keys or keys == "" then return nil, nil end
  local ctx = engine and engine.context
  local st = M.session(ctx)
  if not st then return nil, nil end
  if apply_tw == nil then
    apply_tw = (not ctx) or (ctx:get_option("zh_hant_tw") ~= false and not ctx:get_option("zh_hans"))
  end
  local ckey = (apply_tw and "1\t" or "0\t") .. keys
  local hit = st.cc_cur[ckey]
  if hit ~= nil then return hit[1] or nil, hit[2] end
  hit = st.cc_prev[ckey]
  if hit ~= nil then return hit[1] or nil, hit[2] end
  local tr = M.clean_translator(engine)
  if not tr then return nil, nil end
  local text, at = query_convert(tr, keys, apply_tw, true)
  cache_writer(st)
  if st.cc_n >= CONV_GEN_MAX then
    st.cc_prev, st.cc_cur, st.cc_n = st.cc_cur, {}, 0
  end
  st.cc_cur[ckey] = { text, at }
  st.cc_n = st.cc_n + 1
  return text or nil, at
end

function M.clean_convert(engine, keys, apply_tw)
  local text = M.clean_info(engine, keys, apply_tw)
  return text
end

-- Two-generation cache helpers for typo window results.
function M.typo_get(ctx, key)
  local st = M.session(ctx)
  if not st then return nil end
  local hit = st.tw_cur[key]
  if hit ~= nil then return hit end
  return st.tw_prev[key]
end

function M.typo_put(ctx, key, val)
  local st = M.session(ctx)
  if not st then return end
  cache_writer(st)
  if st.tw_n >= TYPO_GEN_MAX then
    st.tw_prev, st.tw_cur, st.tw_n = st.tw_cur, {}, 0
  end
  st.tw_cur[key] = val
  st.tw_n = st.tw_n + 1
end

return M
