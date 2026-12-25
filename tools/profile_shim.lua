-- Profiling shim for tools/profile_lua.py. That script stages it as rime.lua
-- in a test double's user dir (never in rime/): librime-lua runs rime.lua
-- once, before any component is created.
--
-- Every Lua component named in the schema's engine list is wrapped, in place
-- in its module table, so that the time between two switches is charged to
-- whoever was running: a component ("asus_lang.translator"), a notifier
-- callback its init connected ("asus_learn.notify"), or "C" (librime itself).
-- Generators (translators, filters) run in coroutines: the global yield and
-- each filter's input:iter() hand the time back to "C" while the candidate
-- travels through librime, so a filter is charged only for its own work.
--
-- os.clock() has 1 ms resolution on Windows (MSVC clock() is wall time), so a
-- switch charges 0 or 1 tick; summed over thousands of switches the result is
-- an unbiased sample of where the time goes.
--
-- Known gap: when a Lua processor makes librime translate right away
-- (ctx.input = ..., refresh), the rest of that processor's call after the
-- translation is charged to "C".
--
-- Control from Python (properties): _prof_phase=<name> starts charging to a
-- new phase, _prof_dump=<path> writes the table (TSV), _prof_reset clears it.

local COMPONENTS = __COMPONENTS__
local BALLAST_MB = __BALLAST_MB__
local GC_MODE = __GC_MODE__  -- nil: leave the collector as librime-lua set it
local INIT_HEAP = __INIT_HEAP__  -- measure the heap around every init (slow: 26 components, two inits a session)

local clock = os.clock
local stats = { type = {} }  -- phase -> owner -> { seconds, calls }
local phase = "type"
local current, last = "C", clock()
local patched_tables, wrapped_objects = 0, 0
local notes = {}
local inits = {}  -- component -> { KB its init left on the heap, sessions }

local function charge(now)
  local ps = stats[phase]
  local s = ps[current]
  if not s then s = { 0, 0 }; ps[current] = s end
  s[1] = s[1] + (now - last)
  last = now
end

-- Switch to `name`, counting a call; returns the previous owner.
local function enter(name)
  charge(clock())
  local prev = current
  current = name
  local ps = stats[phase]
  local s = ps[name]
  if not s then s = { 0, 0 }; ps[name] = s end
  s[2] = s[2] + 1
  return prev
end

-- Switch to `name` without counting a call.
local function resume(name)
  charge(clock())
  current = name
end

local function finish(prev, ok, ...)
  resume(prev)
  if not ok then error((...), 0) end
  return ...
end

local function wrap_call(name, f)
  return function(...)
    local prev = enter(name)
    return finish(prev, pcall(f, ...))
  end
end

-- Coroutine -> owner, for yields.
local owner = setmetatable({}, { __mode = "k" })
local raw_yield = rawget(_G, "yield") or coroutine.yield

-- Translation rounds: the Lua translators are queried in schema order for
-- each segment; a round starts when the first one is queried. Counted per
-- set of translators that gave at least one candidate ("(round) a+b").
local TRANSLATORS, FIRST_TRANSLATOR = {}, nil
for _, c in ipairs(COMPONENTS) do
  if c.kind == "translator" then
    local name = c.module .. "." .. (c.sub or c.kind)
    TRANSLATORS[name] = true
    FIRST_TRANSLATOR = FIRST_TRANSLATOR or name
  end
end
local round = nil

local function close_round()
  if not round then return end
  local names = {}
  for n in pairs(round) do names[#names + 1] = n end
  table.sort(names)
  local key = "(round) " .. (#names > 0 and table.concat(names, "+") or "none")
  local ps = stats[phase]
  local s = ps[key]
  if not s then s = { 0, 0 }; ps[key] = s end
  s[2] = s[2] + 1
  round = nil
end

local function after_yield(me, ...)
  resume(me)
  return ...
end

yield = function(...)
  local me = owner[coroutine.running()]
  -- A coroutine a Lua component made itself (asus_translate's parts): the
  -- yield goes back to that component, and so does the time.
  if not me then return raw_yield(...) end
  if round and TRANSLATORS[me] then round[me] = true end
  resume("C")
  return after_yield(me, raw_yield(...))
end

local function proxy_input(input, me)
  return setmetatable({}, { __index = function(_, k)
    local v = input[k]
    if k == "iter" then
      return function()
        local f, s, c0 = input:iter()
        return function(_, c)
          resume("C")
          local r = f(s, c)
          resume(me)
          return r
        end, nil, c0
      end
    end
    if type(v) == "function" then
      return function(_, ...) return v(input, ...) end
    end
    return v
  end })
end

local function wrap_gen(name, f, is_filter)
  return function(input, ...)
    local co = coroutine.running()
    local before = owner[co]
    owner[co] = name
    if name == FIRST_TRANSLATOR then
      close_round()
      round = {}
    end
    enter(name)
    if is_filter then input = proxy_input(input, name) end
    local ok, err = pcall(f, input, ...)
    owner[co] = before
    resume("C")
    if not ok then error(err, 0) end
  end
end

-- Notifier callbacks: wrap connect() so that a callback connected while
-- `X.init` runs is charged to `X.notify`.
local function connect_table(obj)
  local mt = debug.getmetatable(obj)
  if type(mt) ~= "table" then return nil end
  if type(rawget(mt, "connect")) == "function" then return mt end
  local idx = rawget(mt, "__index")
  if type(idx) == "table" and type(rawget(idx, "connect")) == "function" then return idx end
  for _, v in pairs(mt) do
    if type(v) == "table" and type(rawget(v, "connect")) == "function" then return v end
  end
  return nil
end

local NOTIFIERS = { "commit_notifier", "select_notifier", "update_notifier", "delete_notifier",
                    "option_update_notifier", "property_update_notifier", "unhandled_key_notifier" }
local seen_tables = {}
local raw_connect = {}  -- notifier field -> original connect

local function patch_notifiers(ctx)
  for _, field in ipairs(NOTIFIERS) do
    local ok, n = pcall(function() return ctx[field] end)
    if ok and n then
      local t = connect_table(n)
      if not t then
        notes[#notes + 1] = "no connect table for " .. field
      elseif not seen_tables[t] then
        seen_tables[t] = true
        patched_tables = patched_tables + 1
        local orig = t.connect
        raw_connect[field] = orig
        t.connect = function(self, fn, ...)
          local base = current:gsub("%.init$", "")
          return orig(self, wrap_call(base .. ".notify", fn), ...)
        end
      end
    end
  end
end

local function dump(path)
  close_round()
  charge(clock())
  local f = assert(io.open(path, "w"))
  f:write("#heap_kb\t", string.format("%.0f", collectgarbage("count")), "\n")
  f:write("#patched_notifier_tables\t", patched_tables, "\n")
  f:write("#wrapped_components\t", wrapped_objects, "\n")
  for _, n in ipairs(notes) do f:write("#note\t", n, "\n") end
  for name, s in pairs(inits) do
    f:write("#init\t", name, "\t", string.format("%.1f", s[1]), "\t", s[2], "\n")
  end
  for ph, ps in pairs(stats) do
    for name, s in pairs(ps) do
      f:write(ph, "\t", name, "\t", string.format("%.6f", s[1]), "\t", s[2], "\n")
    end
  end
  f:close()
end

-- KB in use after collecting until it no longer shrinks. One full collection
-- is not enough: what has a finalizer (every librime object) only gives its
-- memory back at the next one, and what that kept alive at the one after.
-- (librime 1.13.1's librime-lua collects at every key, so there one did; since
-- 1.17 thousands of such objects are waiting.)
local function live_kb()
  local kb = math.huge
  for _ = 1, 40 do
    collectgarbage()
    local now = collectgarbage("count")
    if kb - now < 1 then return math.min(kb, now) end
    kb = now
  end
  return kb
end

-- How many sessions lua/asus_shared.lua knows, and how many of them hold
-- caches (its local tables, found by name).
local function sessions_known()
  local shared, out = require("asus_shared"), {}
  for _, f in ipairs({ shared.session, shared.release }) do
    for i = 1, 60 do
      local name, value = debug.getupvalue(f, i)
      if not name then break end
      if name == "sessions" or name == "cached" then
        local n = 0
        for _ in pairs(value) do n = n + 1 end
        out[name] = n
      end
    end
  end
  return out.sessions or -1, out.cached or -1
end

local controlled = false
local function control(ctx)
  if controlled then return end
  controlled = true
  local n = ctx.property_update_notifier
  n:connect(function(c, name)
    if name == "_prof_phase" then
      charge(clock())
      phase = c:get_property(name)
      if not stats[phase] then stats[phase] = {} end
    elseif name == "_prof_dump" then
      dump(c:get_property(name))
    elseif name == "_prof_reset" then
      charge(clock())
      stats = { [phase] = {} }
    elseif name == "_prof_heap" then
      -- Live heap, under a label.
      local label = c:get_property(name)
      notes[#notes + 1] = string.format("heap %s: %.0f KB", label, live_kb())
      notes[#notes + 1] = string.format("known %s: %d sessions, %d with caches", label, sessions_known())
      last = clock()
    end
  end)
end

-- Heap each component's init leaves behind (KB, live_kb() around it),
-- summed over every session: "(init KB) <name>", calls = sessions.
local function init_heap(name, kb)
  local s = inits[name]
  if not s then s = { 0, 0 }; inits[name] = s end
  s[1], s[2] = s[1] + kb, s[2] + 1
end

local function wrap_init(name, f)
  return function(env, ...)
    local ctx = env.engine.context
    control(ctx)
    patch_notifiers(ctx)
    local before = INIT_HEAP and live_kb()
    local prev = enter(name .. ".init")
    local ok, err = pcall(f, env, ...)
    resume(prev)
    if before then init_heap(name, live_kb() - before) end
    last = clock()  -- (the collections are not the component's time)
    if not ok then error(err, 0) end
  end
end

local done = setmetatable({}, { __mode = "k" })

local function wrap_component(kind, name, obj)
  local gen = kind == "translator" or kind == "filter"
  local function wrap_func(f)
    if gen then return wrap_gen(name, f, kind == "filter") end
    return wrap_call(name, f)
  end
  if type(obj) == "function" then
    wrapped_objects = wrapped_objects + 1
    -- A bare function has no init: hook the control/notifier setup onto
    -- the first call instead (processors and segmentors get env second).
    local f = wrap_func(obj)
    return f
  end
  if type(obj) ~= "table" or done[obj] then return obj end
  done[obj] = true
  wrapped_objects = wrapped_objects + 1
  if obj.func then obj.func = wrap_func(obj.func) end
  if obj.init then
    obj.init = wrap_init(name, obj.init)
  else
    obj.init = function(env)
      local ctx = env.engine.context
      control(ctx)
      patch_notifiers(ctx)
    end
  end
  if obj.fini then obj.fini = wrap_call(name .. ".fini", obj.fini) end
  return obj
end

for _, c in ipairs(COMPONENTS) do
  local ok, m = pcall(require, c.module)
  if not ok then
    notes[#notes + 1] = "require " .. c.module .. " failed: " .. tostring(m)
  else
    local name = c.module .. "." .. (c.sub or c.kind)
    if c.sub then
      m[c.sub] = wrap_component(c.kind, name, m[c.sub])
    elseif type(m) == "table" then
      wrap_component(c.kind, name, m)
    else
      package.loaded[c.module] = wrap_component(c.kind, name, m)
    end
  end
end

-- Collection cycles, per phase: an object that counts when it is collected
-- and leaves a new one behind for the next cycle.
local function sentinel()
  setmetatable({}, { __gc = function()
    local ps = stats[phase]
    local s = ps["(gc cycles)"]
    if not s then s = { 0, 0 }; ps["(gc cycles)"] = s end
    s[2] = s[2] + 1
    sentinel()
  end })
end
sentinel()

if GC_MODE then
  notes[#notes + 1] = "gc mode " .. GC_MODE .. " (was " .. tostring(collectgarbage(GC_MODE)) .. ")"
end

-- The six Lua translators run as one (lua/asus_translate.lua): it reports
-- which of its parts gave candidates for each segment.
if TRANSLATORS["asus_translate.translator"] then
  local ok, merged = pcall(require, "asus_translate")
  if ok and type(merged) == "table" then
    FIRST_TRANSLATOR = nil  -- (rounds come from the hook, not from yields)
    merged.on_round = function(names)
      local ps = stats[phase]
      local key = "(round) " .. (#names > 0 and table.concat(names, "+") or "none")
      local s = ps[key]
      if not s then s = { 0, 0 }; ps[key] = s end
      s[2] = s[2] + 1
    end
  end
end

if BALLAST_MB > 0 then
  -- Live Lua objects that do nothing: shows whether every call pays for the
  -- size of the Lua heap (a full collection per call).
  local b = {}
  for i = 1, math.floor(BALLAST_MB * 1024 * 1024 / 64) do b[i] = { i } end
  rawset(_G, "__prof_ballast", b)
end
