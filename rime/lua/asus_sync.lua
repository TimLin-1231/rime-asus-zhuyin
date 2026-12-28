-- asus_sync.lua
-- Multi-device sync of what asus_learn.lua learned (asus_learn.userdb),
-- through a folder that a cloud drive mirrors (Google Drive), on Windows and
-- macOS. Driven by asus_learn.lua; nothing else calls it.
--
-- Configured in the user folder's installation.yaml, with Rime's own keys:
--   sync_dir: <folder>         without it nothing happens at all: no file is
--                              read from or written to any sync folder and
--                              no tombstone is recorded. <user dir>/sync
--                              counts as not set: librime 1.18+ writes that
--                              default into every installation.yaml
--   installation_id: <id>      this device's folder name (letters, digits, - _ .)
--
-- Files:
--   <sync_dir>/daohui/<id>/asus_learn.txt   this device's snapshot:
--       #daohui-asus-learn v1<TAB><installation_id><TAB><unix time>
--       key<TAB>value                         (keys contain tabs: the value is
--       ...                                    after the last one), as stored
--       #end<TAB><number of key lines>        (a file without it is incomplete
--                                              - still being synced - and skipped)
--     Written whole (temporary file + rename), only when the lines changed.
--     The folder <sync_dir>/daohui/<id>/ is made by the settings app; on
--     macOS this module makes it too (mkdir -p, only below a sync_dir that
--     exists), on Windows it cannot without a console window flashing up,
--     so it waits for it.
--   <user dir>/daohui_sync_request           written by the settings app to ask
--       for a sync: first line anything that changes per request (a time),
--       then one line per other device's installation_id (the folders under
--       <sync_dir>/daohui/; Lua cannot list a folder). Devices imported once
--       are remembered, so later requests may list fewer.
--
-- When:
--   * at IME start (the first session of the process): import, then export
--   * when daohui_sync_request has changed (looked at, at most every
--     asus_sync/check_seconds, default 3, on a key press): installation.yaml
--     is read again, then import and export
--   * when there are peers or new local data, recheck on the first key
--     after a pause every asus_sync/export_minutes (default 30). Drive
--     may deliver the other computer's snapshot after a scheduled run.
--   Lua only runs on key presses and new sessions: a request written while
--   nobody types is handled at the next key (or at the next IME start), and
--   what does not fit into a moment goes on at the keys after it ("Work, a
--   little at a time" below).
--
-- Import (per other device, skipped while its snapshot's first line is the
-- one imported last): idempotent and order-independent.
--   * weighted values ("name w t|..."; keys c x e w n m): per key and name
--     the entry with the larger weight at a common time wins (asus_learn's
--     decay: w * 0.5^(age / half life)), kept as written by its device, with
--     that device's time stamp (so importing a copy of the same data, or an
--     A -> B -> A round trip, changes nothing); entries decayed below the
--     prune level are dropped; e/m keep 1 entry, n keeps 8, as asus_learn does
--   * "r" (pair learned) fills in what is missing; "b" (never predict), "q",
--     "d" and anything newer: the local value wins, missing ones are filled
--   * tombstones ("~\t<key>" = "name t|..."; name "*" = the whole key),
--     recorded when the user forgets something (Shift+BackSpace,
--     Shift/Ctrl+Delete): an entry stamped at or before the tombstone's time
--     is dropped, here and in every import; an entry stamped later was
--     learned again since and stays. An "r" value has no stamp: it stays
--     only when its "c" entry was learned again after the tombstone.
--     Tombstones are imported too (so a third device honours them) and are
--     dropped after TOMB_DAYS.
-- Not exported: librime's metadata ("\1/..."), this module's bookkeeping
-- ("\2sync\t<device>" = first line imported last), keys of librime's own
-- sync ("w \t..." = "c=0 d=0 t=1": RimeSyncUserData backs up the two-field
-- keys of every *.userdb and merges them back under the first field plus a
-- space, which asus_learn never reads), and weighted keys with nothing left.

local clock = require("asus_clock")

local M = {}

local MAGIC = "#daohui-asus-learn v1"
local HEADER = "^#daohui%-asus%-learn v1\t([^\t]*)\t%d+$"
local SNAPSHOT = "asus_learn.txt"
local REQUEST = "daohui_sync_request"
local TOMB_DAYS = 180
local MARK = "\2sync\t"
local MAPS = { c = true, p = true, x = true, e = true, w = true, n = true, m = true }
local ID = "^[%w][%w%-_.]*$"

local learn         -- from asus_learn.lua: {db=, half_life=, prune=, keep=, reload=}
local cfg           -- {dir=, root=, id=, own=} while sync_dir is set
local request_path
local token         -- daohui_sync_request content handled last
local check_every, export_every = 3, 30 * 60
local last_check, last_export, last_key_at = 0, 0, 0
local last_body = nil  -- cached body of our last written snapshot (avoids slow cloud read)
local has_peers = false
local dirty = false
local warned = false

local function warn(msg)
  if log and log.warning then log.warning("asus_sync.lua: " .. msg) end
end

local function join(a, b)
  if a:sub(-1) == "/" or a:sub(-1) == "\\" then return a .. b end
  return a .. "/" .. b
end

local function read_file(path)
  local f = io.open(path, "rb")
  if not f then return nil end
  local s = f:read("a")
  f:close()
  return s
end

-- Work, a little at a time ------------------------------------------------------
-- A year of learning is some 37,000 lines. Taking in another device's snapshot
-- in one go kept the key press that started it waiting for 1.8 s, writing our
-- own for 0.6 s (measured 2026-12-23). So a sync is a job: a coroutine that goes
-- on for a moment at every key press until it is done. Reading may go on while
-- the user composes; the database and the sync folder are only written outside
-- a composition, the folder after a pause in the typing (a cloud drive can be
-- slow). A turn handles at least PER_MS records per millisecond it may take, so
-- a small database is always done at once, however busy the computer is.
local TURN_MS = { start = 100, request = 30, idle = 10, composing = 2 }
local PER_MS = 20
local PAUSE_SEC = 2
local job        -- the coroutine at work, one at a time
local turn = {}  -- this key press: {left=, till=, composing=, paused=}

-- In a job, once per record: when this turn is over, the rest waits for the
-- next one.
local function step()
  turn.left = turn.left - 1
  if turn.left <= 0 and clock.fast_ms() >= turn.till then coroutine.yield() end
end

-- In a job: go on only outside a composition (paused: and only after a pause).
local function wait_for_idle(paused)
  while turn.composing or (paused and not turn.paused) do coroutine.yield() end
end

local function take_turn(ms, composing, paused)
  turn = { left = ms * PER_MS, till = clock.fast_ms() + ms, composing = composing, paused = paused }
  local ok, err = coroutine.resume(job)
  if coroutine.status(job) == "dead" then job = nil end
  if not ok then
    dirty = true  -- (export again, in half an hour)
    warn(tostring(err))
  end
end

-- Start `work`; what was going on is dropped (a new request does all of it).
local function begin(work, ms)
  job = coroutine.create(work)
  take_turn(ms, false, true)
end

-- installation.yaml ------------------------------------------------------------
-- A YAML scalar as librime (yaml-cpp) or a person writes it: "double" (with
-- escapes), 'single' or plain; nil for null / empty.
local ESC = { ["\\"] = "\\", ['"'] = '"', ["/"] = "/", t = "\t", n = "\n", r = "\r", [" "] = " ", ["0"] = "\0" }
local function scalar(s)
  local q = s:sub(1, 1)
  local out, i = {}, 2
  if q == '"' then
    while i <= #s do
      local c = s:sub(i, i)
      if c == '"' then return table.concat(out) end
      if c == "\\" then
        local n = s:sub(i + 1, i + 1)
        local len = ({ x = 2, u = 4, U = 8 })[n]
        if len then
          local cp = tonumber(s:sub(i + 2, i + 1 + len), 16)
          if not cp then return nil end
          out[#out + 1] = n == "x" and string.char(cp) or utf8.char(cp)
          i = i + 2 + len
        else
          out[#out + 1] = ESC[n] or n
          i = i + 2
        end
      else
        out[#out + 1] = c
        i = i + 1
      end
    end
    return nil  -- (unterminated)
  elseif q == "'" then
    while i <= #s do
      local c = s:sub(i, i)
      if c == "'" then
        if s:sub(i + 1, i + 1) ~= "'" then return table.concat(out) end
        i = i + 1
      end
      out[#out + 1] = c
      i = i + 1
    end
    return nil
  end
  s = s:gsub("%s+#.*$", ""):gsub("%s+$", "")
  if s == "" or s == "~" or s:lower() == "null" then return nil end
  return s
end

local function installation()
  local out = {}
  for line in (read_file(join(rime_api.get_user_data_dir(), "installation.yaml")) or ""):gmatch("[^\r\n]+") do
    local k, v = line:match("^([%w_]+):%s*(.-)%s*$")
    if k == "sync_dir" or k == "installation_id" then out[k] = scalar(v) end
  end
  return out
end

-- A path to compare, only with one in the same encoding: one kind of slash,
-- none at the end, one case on Windows.
local function norm(p)
  p = p:gsub("\\", "/"):gsub("/+$", "")
  return package.config:sub(1, 1) == "\\" and p:lower() or p
end

-- The folder to sync through, as io.open takes it (nil: none was chosen).
-- installation.yaml is UTF-8, but on Windows io.open and get_user_data_dir()
-- use the system's encoding (Big5 in Taiwan): by the file's text a folder like
-- 我的雲端硬碟 cannot be opened, and <user dir>/sync not be recognised below
-- 輸入法. get_sync_dir() is the same setting as librime read it when it
-- started, converted. The file is newer than that when it has changed since
-- this process first read it, or plainly says something else; then its text has
-- to do until librime starts again (the settings app's sync makes it).
local first_text
local function chosen_folder(text)
  if first_text == nil then first_text = text or false end
  if not text then return nil end
  local read = rime_api.get_sync_dir and rime_api.get_sync_dir() or ""
  local newer = read == "" or text ~= first_text
  if not newer then
    local wide, wide_read = text:find("[\x80-\xff]"), read:find("[\x80-\xff]")
    if not (clock.windows and wide and wide_read) then newer = norm(text) ~= norm(read) end
  end
  local dir = newer and text or read
  return norm(dir) ~= norm(join(rime_api.get_user_data_dir(), "sync")) and dir or nil
end

local function configure()
  local inst = installation()
  local dir, id = chosen_folder(inst.sync_dir), inst.installation_id
  if not dir or not id or not id:match(ID) then
    cfg = nil
    return
  end
  local root = dir .. "/daohui"  -- (not join(): the last byte of a Big5 name can be a backslash)
  cfg = { dir = dir, root = root, id = id, own = join(join(root, id), SNAPSHOT) }
end

-- Values -----------------------------------------------------------------------
-- Weighted entries of a value, as written: name -> {w=, t=, s=item text}.
local function items(v)
  local out = {}
  for item in (v or ""):gmatch("[^|]+") do
    local name, w, t = item:match("^(.-) ([%d%.e%-]+) (%d+)$")
    w, t = tonumber(w), tonumber(t)
    if name and w and t and w > 0 then out[name] = { w = w, t = t, s = item } end
  end
  return out
end

-- Does entry a outweigh b at any common time? (log2 of the weight at time 0.)
-- Ties: the later stamp, then the text, so the winner never depends on
-- which side is local.
local function beats(a, b)
  local hl = learn.half_life()
  local sa, sb = math.log(a.w, 2) + a.t / hl, math.log(b.w, 2) + b.t / hl
  if sa ~= sb then return sa > sb end
  if a.t ~= b.t then return a.t > b.t end
  return a.s > b.s
end

-- Is a weight w stamped t worth keeping?
local function live(w, t, now)
  return w * 0.5 ^ (math.max(0, now - t) / learn.half_life()) >= learn.prune
end

local function compose(map, keep, now)
  local names = {}
  for name, e in pairs(map) do
    if live(e.w, e.t, now) then names[#names + 1] = name end
  end
  table.sort(names, function(a, b) return beats(map[a], map[b]) end)
  local parts = {}
  for i, name in ipairs(names) do
    if keep and i > keep then break end
    parts[#parts + 1] = map[name].s
  end
  return table.concat(parts, "|")
end

-- Tombstones: name -> time ("*": the whole key).
local function tombs(v)
  local out = {}
  for item in (v or ""):gmatch("[^|]+") do
    local name, t = item:match("^(.-) (%d+)$")
    if name then out[name] = math.max(out[name] or 0, tonumber(t)) end
  end
  return out
end

local function tomb_text(map, now)
  local names = {}
  for name, t in pairs(map) do
    if now - t <= TOMB_DAYS * 86400 then names[#names + 1] = name end
  end
  table.sort(names)
  local parts = {}
  for i, name in ipairs(names) do parts[i] = name .. " " .. map[name] end
  return table.concat(parts, "|")
end

local function buried(tm, name, t)
  if not tm then return false end
  local when = math.max(tm["*"] or 0, tm[name] or 0)
  return when > 0 and t <= when
end

-- "r\t<keys>\t<chosen>" = rejected: was the pair learned again after `when`?
-- (get: key -> value, of the side the r value comes from)
local function relearned(get, rkey, rejected, when)
  local k, c = rkey:match("^r\t(.*)\t([^\t]*)$")
  local e = k and items(get("c\t" .. k .. "\t" .. rejected))[c]
  return e ~= nil and e.t > when
end

-- Import -----------------------------------------------------------------------
-- Drop what tombstone map tm buries from the local value of key.
local function bury(db, key, tm, now)
  local v = db:fetch(key)
  if not v then return false end
  local kind = key:match("^([^\t]*)\t")
  if MAPS[kind] then
    local map, hit = items(v), false
    for name, e in pairs(map) do
      if buried(tm, name, e.t) then map[name], hit = nil, true end
    end
    if not hit then return false end
    local s = compose(map, learn.keep[kind], now)
    if s == "" then db:erase(key) else db:update(key, s) end
    return true
  elseif kind == "r" and tm["*"] and not relearned(function(k) return db:fetch(k) end, key, v, tm["*"]) then
    db:erase(key)
    return true
  end
  return false
end

-- One line of another device's snapshot (text: all of it); true when it changed
-- what is stored here.
local function merge(db, text, key, v, now)
  local kind = key:match("^([^\t]*)\t")
  if kind == "" or kind:byte(1) <= 0x20 or kind:sub(-1) == " " then return false end
  local old = db:fetch(key)
  local new
  if MAPS[kind] then
    local tm = tombs(db:fetch("~\t" .. key))
    local map, hit = items(old), false
    for name, e in pairs(items(v)) do
      if not buried(tm, name, e.t) and live(e.w, e.t, now) and (not map[name] or beats(e, map[name])) then
        map[name], hit = e, true
      end
    end
    if hit then new = compose(map, learn.keep[kind], now) end
  elseif not old then
    local when = kind == "r" and tombs(db:fetch("~\t" .. key))["*"]
    local function theirs(k)
      local _, last = text:find("\n" .. k .. "\t", 1, true)
      return last and text:match("^[^\t\r\n]*", last + 1)
    end
    if not when or relearned(theirs, key, v, when) then new = v end
  end
  if not new or new == "" or new == old then return false end
  db:update(key, new)
  return true
end

-- True when changed, false when checked and unchanged, nil when not ready.
local function import(peer, now)
  local db = learn.db()
  wait_for_idle()
  local text = read_file(join(join(cfg.root, peer), SNAPSHOT))
  if not text then return nil end
  local header = text:match("^([^\r\n]*)\r?\n")
  local id = header and header:match(HEADER)
  if id ~= peer or id == cfg.id then return nil end
  if db:fetch(MARK .. peer) == header then return false end
  -- First only look: is the file complete, where are its tombstones, and where
  -- the lines that differ from what is stored here (after the first sync, few).
  -- Positions, not strings: thousands of strings kept from key press to key
  -- press would slow down every garbage collection.
  local buries, differs, n, complete = {}, {}, 0, false
  for at, line in text:gmatch("()([^\r\n]*)\r?\n") do
    step()
    local count = line:match("^#end\t(%d+)$")
    if count then
      complete = tonumber(count) == n
      break
    end
    if line:sub(1, 1) ~= "#" then
      local k, v = line:match("^(.*)\t([^\t]*)$")
      if k and k:find("\t", 1, true) then
        n = n + 1
        if k:sub(1, 2) == "~\t" then buries[#buries + 1] = at
        elseif db:fetch(k) ~= v then differs[#differs + 1] = at end
      end
    end
  end
  if not complete then return nil end  -- (still being written or synced)
  local function each(positions, apply)
    local changed = false
    for _, at in ipairs(positions) do
      wait_for_idle()
      changed = apply(text:match("^([^\r\n]*)\t([^\t\r\n]*)", at)) or changed
      step()
    end
    return changed
  end
  -- Tombstones first: kept here too (for later imports and other devices).
  local buried_any = each(buries, function(tk, v)
    local old = db:fetch(tk)
    local map = tombs(old)
    for name, t in pairs(tombs(v)) do map[name] = math.max(map[name] or 0, t) end
    local s = tomb_text(map, now)
    local changed = s ~= (old or "")
    if changed then
      if s == "" then db:erase(tk) else db:update(tk, s) end
    end
    return bury(db, tk:sub(3), tombs(s), now) or changed
  end)
  local merged_any = each(differs, function(key, v) return merge(db, text, key, v, now) end)
  wait_for_idle()
  db:update(MARK .. peer, header)
  return buried_any or merged_any
end

-- Export -----------------------------------------------------------------------
-- <sync_dir>/daohui/<id>/, below a sync_dir that exists (never a cloud
-- folder that is not mounted). Not on Windows: a console window would flash.
local function make_dir()
  local dir = join(cfg.root, cfg.id)
  local probe = not clock.windows and io.open(cfg.dir, "r")  -- (a folder opens on macOS)
  if not probe then
    if not warned then warn("folder " .. dir .. " is missing; the settings app makes it") end
    warned = true
    return false
  end
  probe:close()
  os.execute("mkdir -p '" .. dir:gsub("'", "'\\''") .. "'")
  return true
end

-- Is anything of a weighted value left? (items() without the tables)
local function any_live(v, now)
  for item in v:gmatch("[^|]+") do
    local w, t = item:match(" ([%d%.e%-]+) (%d+)$")
    w, t = tonumber(w), tonumber(t)
    if w and t and w > 0 and live(w, t, now) then return true end
  end
  return false
end

-- (temporary file + rename); false when that did not work.
local function write_snapshot(body, now)
  local tmp = cfg.own .. ".tmp"
  local f = io.open(tmp, "wb")
  if not f and make_dir() then f = io.open(tmp, "wb") end
  if not f then return false end
  local wrote = f:write(MAGIC, "\t", cfg.id, "\t", tostring(now), "\n", body)
  if not f:close() or not wrote then os.remove(tmp); return false end
  if os.rename(tmp, cfg.own) then return true end
  local bak = cfg.own .. ".bak"  -- (Windows: no rename over a file)
  os.remove(bak)
  local moved_old = os.rename(cfg.own, bak)
  if not moved_old then os.remove(tmp); return false end
  if not os.rename(tmp, cfg.own) then
    if moved_old then os.rename(bak, cfg.own) end
    os.remove(tmp)
    return false
  end
  if moved_old then os.remove(bak) end
  return true
end

-- Write our own snapshot, if it changed (in a job).
local function export(now)
  local db = learn.db()
  last_export, dirty = now, false  -- (what is learned from here on is for the next one)
  -- One query, however many key presses this takes: a LevelDB iterator goes on
  -- showing the database as it was when the query was made.
  local q = db:query("")
  if not q then return end
  local parts, lines, n, expired = {}, {}, 0, {}
  for k, v in q:iter() do
    step()
    local kind = k:match("^([^\t]*)\t")
    if kind and kind ~= "" and kind:byte(1) > 0x20 and kind:sub(-1) ~= " " and not k:find("[\r\n]")
        and not v:find("[\r\n]") then
      local keep = true
      if kind == "~" then
        keep = tomb_text(tombs(v), now) ~= ""
        if not keep then expired[#expired + 1] = k end
      elseif MAPS[kind] then
        keep = any_live(v, now)
      end
      if keep then
        n = n + 1
        lines[#lines + 1] = k .. "\t" .. v .. "\n"
        if #lines == 256 then  -- (few long strings: see import)
          parts[#parts + 1] = table.concat(lines)
          lines = {}
        end
      end
    end
  end
  q = nil
  collectgarbage()  -- release the LevelDB iterator before writing
  parts[#parts + 1] = table.concat(lines) .. "#end\t" .. n .. "\n"
  local body = table.concat(parts)
  wait_for_idle(true)
  for _, k in ipairs(expired) do  -- (unless the user forgot it again meanwhile)
    if tomb_text(tombs(db:fetch(k)), now) == "" then db:erase(k) end
  end
  if last_body == nil then  -- (not known: this process has not written it)
    local old = read_file(cfg.own)
    local first = old and old:find("\n", 1, true)
    if first and old:sub(first + 1) == body then last_body = body end
  end
  if last_body == body then return n end
  if write_snapshot(body, now) then last_body = body; return n end
  dirty = true  -- (a folder that is away now may be back in half an hour)
end

-- Local only. Match the request, not just the previous file's date: a
-- successful sync can legitimately leave the snapshot itself unchanged.
local function receipt(request, count, checked, pending)
  local seq = (request or ""):match("^(%d+)[\r\n]")
  if not seq then return end
  local f = io.open(join(rime_api.get_user_data_dir(), "daohui_learn_status"), "wb")
  if not f then return end
  f:write(table.concat({ cfg.id, seq, os.time(), count or -1, checked, pending }, "\t"), "\n")
  f:close()
end

-- Import from every other device, then export (in a job).
local function run(now, request)
  local db = learn.db()
  local peers, seen = {}, { [cfg.id] = true }
  local function add(p)
    if p and p:match(ID) and not seen[p] then
      seen[p] = true
      peers[#peers + 1] = p
    end
  end
  local first = true
  for line in (request or ""):gmatch("[^\r\n]+") do
    if not first then add(line:match("^%s*(.-)%s*$")) end
    first = false
  end
  local q = db:query(MARK)
  if q then
    for k in q:iter() do
      if k:sub(1, #MARK) ~= MARK then break end
      add(k:sub(#MARK + 1))
    end
  end
  q = nil
  collectgarbage()
  has_peers = #peers > 0
  local changed, checked = false, 0
  for _, p in ipairs(peers) do
    local ok, hit = pcall(import, p, now)
    if not ok then warn("import from " .. p .. ": " .. tostring(hit)) end
    if ok and hit ~= nil then checked = checked + 1 end
    changed = (ok and hit) or changed
  end
  if changed then
    wait_for_idle()
    learn.reload()
  end
  local count = export(now)
  receipt(request, count, checked, #peers - checked)
end

-- API for asus_learn.lua -------------------------------------------------------
-- At the first session of the process, with the database open.
function M.start(api, config)
  learn = api
  check_every = tonumber(config:get_string("asus_sync/check_seconds") or "") or check_every
  local minutes = tonumber(config:get_string("asus_sync/export_minutes") or "")
  if minutes then export_every = minutes * 60 end
  request_path = join(rime_api.get_user_data_dir(), REQUEST)
  token = read_file(request_path)
  configure()
  local now = os.time()
  last_check = now
  if cfg then begin(function() run(now, token) end, TURN_MS.start) end
end

-- On every key press (cheap: a clock read, and a moment of the job at work;
-- never runs cloud disk I/O while composing, and puts off periodic exports to a
-- brief pause between keys, so that Google Drive latency never freezes active
-- typing or triggers IPC timeouts).
function M.tick(composing)
  if not learn then return end
  local now = os.time()
  local paused = last_key_at == 0 or now - last_key_at >= PAUSE_SEC
  last_key_at = now
  if job then take_turn(composing and TURN_MS.composing or TURN_MS.idle, composing, paused) end
  if composing then return end
  if now - last_check < check_every then return end
  last_check = now
  local request = read_file(request_path)
  if request and request ~= token then
    token = request
    last_body = nil
    configure()
    job = nil
    if cfg then begin(function() run(now, request) end, TURN_MS.request) end
  elseif cfg and not job and (dirty or has_peers) and paused and now - last_export >= export_every then
    begin(function() run(now, token) end, TURN_MS.idle)
  end
end

-- Something was written to the database.
function M.changed()
  dirty = true
end

-- The user forgot entry `name` of `key` (nil: the whole key).
function M.forgot(key, name)
  if not cfg or not learn then return end
  local db = learn.db()
  local tk = "~\t" .. key
  local map = tombs(db:fetch(tk))
  local now = os.time()
  map[name or "*"] = now
  db:update(tk, tomb_text(map, now))
  dirty = true
end

return M
