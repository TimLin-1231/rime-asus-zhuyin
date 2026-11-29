-- asus_shift.lua
-- Double-tap Shift switches between Chinese and English mode.
--
-- A single Shift tap never switches modes; a quick double tap of Shift
-- (either side) toggles ascii_mode. What is being typed is committed first
-- (Chinese as converted, English mode's word as typed), so raw keys are
-- never dumped into the document.
--
-- This has to come before every other processor but asus_caps (which only
-- re-sends a key without the Caps Lock bit, through this one too): a tap is
-- a Shift press and release with no other key in between, and every later
-- processor may take a key for itself. For the same reason the Caps Lock
-- key, which goes to the program in Chinese mode on Windows (asus_caps.lua),
-- is sent there from here, after it has broken a tap sequence. When this lived in asus_keys.lua, English mode's letters
-- (asus_english.lua, an earlier processor) never reached it, so Shift+O,
-- Shift+K typed quickly counted as two taps and "OK" ended in Chinese mode.
--
-- Being first after asus_caps, it also tells asus_lang.lua where one key
-- event ends and the next begins (key_tick, for the segmentation guard), and
-- asus_list.lua that a key is coming.
--
--   processor  lua_processor@*asus_shift  (first after asus_caps)

local kRejected, kNoop = 0, 2
local XK_Shift_L, XK_Shift_R = 0xffe1, 0xffe2
local caps = require("asus_caps")
local TAP_MAX_MS = 300     -- a Shift press held longer than this is not a tap
local DOUBLE_TAP_MS = 400  -- max gap between the two taps

-- Wall-clock milliseconds on Windows and macOS (asus_clock.lua: os.clock()
-- is wall time only with the Microsoft C runtime).
local now_ms = require("asus_clock").now_ms

local function toggle_ascii(ctx)
  local to_ascii = not ctx:get_option("ascii_mode")
  if ctx:is_composing() then
    ctx:commit()
  end
  ctx:set_option("ascii_mode", to_ascii)
end

-- Returns true when the Shift event completed a double tap.
local function track_shift(env, key)
  local t = now_ms()
  local code = key.keycode
  if not key:release() then
    if key:ctrl() or key:alt() then
      env.shift_down = nil
    elseif env.shift_down ~= code then  -- ignore auto-repeat
      env.shift_down, env.shift_down_at = code, t
    end
    return false
  end
  local is_tap = env.shift_down == code and (t - env.shift_down_at) <= TAP_MAX_MS
  env.shift_down = nil
  if not is_tap then
    env.last_tap_at = nil
    return false
  end
  if env.last_tap_at and (t - env.last_tap_at) <= DOUBLE_TAP_MS then
    env.last_tap_at = nil
    return true
  end
  env.last_tap_at = t
  return false
end

local function init(env)
  env.shift_down, env.shift_down_at, env.last_tap_at = nil, 0, nil
end

local function func(key, env)
  local code = key.keycode
  if not key:release() then
    require("asus_lang").key_tick()
    -- (...and the open list gets its real candidates back before anything
    -- else looks at them.)
    require("asus_list").before_key(key, env.engine.context)
  end
  if code == XK_Shift_L or code == XK_Shift_R then
    if track_shift(env, key) then
      toggle_ascii(env.engine.context)
    end
  elseif not key:release() then
    env.shift_down, env.last_tap_at = nil, nil  -- any other key breaks a tap sequence
  end
  if code == caps.XK_Caps_Lock and caps.ignores_caps(env.engine.context) then
    return kRejected  -- only toggles the light (asus_caps.lua)
  end
  return kNoop  -- every key goes on (ascii_composer has Shift configured as noop)
end

return { init = init, func = func, toggle_ascii = toggle_ascii }
