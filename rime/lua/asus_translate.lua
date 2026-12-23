-- asus_translate.lua
-- The schema's six Lua translators run as one lua_translator:
--   asus_fix*translator, asus_symbols*translator, asus_shortcuts,
--   asus_lang*translator, asus_typo*translator, asus_edit*translator
-- (each still lives in its own file and works as before).
--
-- Why one: the librime-lua of librime up to 1.16 (DaoHui for Windows until
-- 0.17.4.23, for Mac until 1.1.2.34) runs a FULL Lua garbage
-- collection whenever a LuaTranslation is destroyed. Every Lua translator
-- makes one for each segment it is asked about, with candidates or without:
-- six translators were six full collections per key and twenty on Enter. A
-- full collection walks the whole Lua heap, which grows with every session
-- the server keeps (one per application): with the learned data and eight
-- extra sessions, 6 of the 8.4 ms of a key and 16 of the 17 ms of Enter were
-- these collections (tools/profile_lua.py, 2026-12-11). One translator here
-- means one collection per key there.
--
-- Since ec52e48 (librime 1.17) it is one full collection in 256, and small
-- steps that do not keep up: 19 MB of garbage piled up and then some key
-- waited 100-200 ms for all of it. So each commit collects (2026-12-23,
-- librime 1.19.0: keys over 50 ms 53 -> 3 of 5,041). Waiting until the heap
-- has doubled does not work: objects with finalizers are only freed by the
-- next collection, so what one collection leaves is no measure.
--
-- Each part keeps its own env ({engine, name_space}) with its own init and
-- fini, as a separate translator had. For each segment every part is started
-- in schema order and run up to its first candidate, as librime does when it
-- queries translators; their candidates are then merged the way librime's
-- MergedTranslation merges translations (Translation::Compare: the one
-- nearer the start first, then the longer, then the higher quality; ties go
-- to the earlier part).
--
-- One difference remains when two parts give candidates for the same
-- segment: librime elects by comparing neighbouring translations only, and
-- the script translator's candidates are now compared with this one stream
-- rather than with each part. It did not happen once in 40,690 keys of 21
-- dev sets (2026-12-11). tools/profile_lua.py counts such segments through
-- M.on_round ("(round)" lines) and tests/test_lua_heap.py checks for none.
--
-- Schema: in engine/translators, after punct_translator (where asus_symbols
-- was) and before script_translator:
--   - lua_translator@*asus_translate

local PARTS = {
  { "asus_fix", "translator", "asus_fix" },
  { "asus_symbols", "translator", "asus_symbol" },
  { "asus_shortcuts", nil },
  { "asus_lang", "translator" },
  { "asus_typo", "translator", "asus_fix" },
  { "asus_edit", "translator" },
}

local function warn(msg)
  if log and log.error then log.error("asus_translate.lua: " .. msg) end
end

-- librime 1.17 or newer: its librime-lua leaves garbage behind.
local function piles_up()
  local ok, v = pcall(function() return rime_api.get_rime_version() end)
  local major, minor = tostring(ok and v or ""):match("^(%d+)%.(%d+)")
  if not major then return false end
  major, minor = tonumber(major), tonumber(minor)
  return major > 1 or (major == 1 and minor >= 17)
end

local M = {}

function M.init(env)
  if piles_up() then
    env.commit_conn = env.engine.context.commit_notifier:connect(function() collectgarbage() end)
  end
  env.parts = {}
  for _, spec in ipairs(PARTS) do
    local name = spec[1] .. (spec[2] and ("*" .. spec[2]) or "")
    local ok, mod = pcall(require, spec[1])
    local obj = nil
    if ok and spec[2] then
      obj = type(mod) == "table" and mod[spec[2]] or nil
    elseif ok then
      obj = mod
    end
    if not ok or not obj then
      warn(name .. ": " .. (ok and "not found" or tostring(mod)))
    elseif type(obj) == "table" and type(obj.func) ~= "function" then
      warn(name .. ": no func")
    else
      local part = { name = name, env = { engine = env.engine, name_space = env.name_space } }
      part.tag = spec[3]
      if type(obj) == "function" then
        part.func = obj
      elseif type(obj) == "table" and type(obj.func) == "function" then
        part.func, part.fini = obj.func, obj.fini
        if obj.init then
          local iok, err = pcall(obj.init, part.env)
          if not iok then
            warn(name .. " init: " .. tostring(err))
            part.func = nil
          end
        end
      end
      if part.func then env.parts[#env.parts + 1] = part end
    end
  end
end

function M.fini(env)
  if env.commit_conn then env.commit_conn:disconnect() end
  for _, part in ipairs(env.parts or {}) do
    if part.fini then
      local ok, err = pcall(part.fini, part.env)
      if not ok then warn(part.name .. " fini: " .. tostring(err)) end
    end
  end
  env.parts = nil
end

-- librime's Candidate::compare: < 0 when a goes first.
local function compare(a, b)
  if a.start ~= b.start then return a.start - b.start end
  if a._end ~= b._end then return b._end - a._end end
  local q = a.quality - b.quality
  if q ~= 0 then return q > 0 and -1 or 1 end
  return 0
end

-- Resume a part; its next candidate in s.head, nil when it is done (or
-- failed: librime-lua logs the error and drops the translation, as here).
local function step(s, ...)
  local ok, c = coroutine.resume(s.co, ...)
  if not ok then
    warn(s.part.name .. ": " .. tostring(c))
    s.head = nil
  elseif coroutine.status(s.co) == "dead" then
    s.head = nil
  else
    s.head = c
  end
end

-- librime's MergedTranslation::Elect: the first translation whose candidate
-- goes before (or ties with) the next one's; the last one if none does.
local function elect(streams)
  for k = 1, #streams - 1 do
    if compare(streams[k].head, streams[k + 1].head) <= 0 then return k end
  end
  return #streams
end

-- Set by tools/profile_shim.lua (test doubles only): called once per query
-- with the names of the parts that gave candidates, to count segments where
-- two parts do (the one case where order can differ, see above).
M.on_round = nil

function M.func(input, seg, env)
  local streams = {}
  for _, part in ipairs(env.parts) do
    -- Mirror the single-tag translators' early returns before allocating
    -- their coroutine stacks. Keep the module checks for standalone use.
    if not part.tag or seg:has_tag(part.tag) then
      local s = { part = part, co = coroutine.create(part.func) }
      step(s, input, seg, part.env)
      if s.head then streams[#streams + 1] = s end
    end
  end
  if M.on_round then
    local names = {}
    for i, s in ipairs(streams) do names[i] = s.part.name end
    M.on_round(names)
  end
  if #streams == 1 then
    -- (the usual case: pass the one part through)
    local s = streams[1]
    while s.head do
      yield(s.head)
      step(s)
    end
    return
  end
  while #streams > 0 do
    local k = elect(streams)
    local s = streams[k]
    yield(s.head)
    step(s)
    if not s.head then table.remove(streams, k) end
  end
end

return M
