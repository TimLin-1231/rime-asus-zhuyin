-- asus_caps.lua
-- Caps Lock does not get in the way of Chinese (Windows).
--
-- ASUS Smart Input keeps typing Chinese while the Caps Lock light is on.
-- Stock Rime does not: ascii_composer with good_old_caps_lock: true rejects
-- the keys that carry the Lock bit (Alt, Ctrl+Shift and Win combinations
-- aside), so with the light on, letters and digits went to the program as
-- typed while the indicator still said 中. The light is shared by every
-- program, so one stray press (Caps Lock sits right above the left Shift)
-- left every other program in Chinese mode that way until Caps Lock was
-- pressed again, once, in any program.
--
-- In Chinese mode
--   * the Caps Lock key goes to the program: it only toggles the light.
--     asus_shift sends it there (ignores_caps below) after counting it as a
--     key between two Shift taps, so ascii_composer never sees it: it no
--     longer switches to English or confirms the composition;
--   * this processor hands every other key that carries the Lock bit to the
--     engine again as if the light were off: without the bit, and letters in
--     the case they have with the light off (the front end sends them as
--     ToUnicodeEx sees them, upper-case, or lower-case with Shift).
-- English mode is left alone: capitals there, as usual.
--
-- Windows only: the reference is ASUS Smart Input, and Squirrel sends Caps
-- Lock differently. tests/test_caps_lock.py.
--
-- Not covered: librime's switcher runs before every schema processor, so
-- with the light on its menu (F4, Control+grave) opens through the re-sent
-- key but its arrow keys arrive with the bit and do nothing; digits, Space,
-- Return and Escape still work. Stripping the bit in the Windows front end
-- would cover that too.
--
--   processor  lua_processor@*asus_caps  (first: every later processor sees
--              the key as it is with the light off)

local kRejected, kAccepted, kNoop = 0, 1, 2
local XK_Caps_Lock = 0xffe5
local WINDOWS = require("asus_clock").windows

-- True when Caps Lock is to be ignored: Windows, Chinese mode.
local function ignores_caps(ctx)
  return WINDOWS and not ctx:get_option("ascii_mode")
end

local function func(key, env)
  if key.keycode == XK_Caps_Lock or not key:caps()
      or not ignores_caps(env.engine.context) then
    return kNoop
  end
  -- repr is "<modifiers>+<name>", e.g. "Lock+S", "Shift+Lock+a",
  -- "Lock+Release+S"; a key name never contains "+" ("plus").
  local mods, name = key:repr():match("^(.-)([^+]+)$")
  if not name or name:sub(1, 2) == "0x" then
    return kNoop  -- a key without a name: left as it was
  end
  mods = mods:gsub("Lock%+", "", 1)
  if name:match("^%a$") then
    name = name == name:upper() and name:lower() or name:upper()
  end
  if env.engine:process_key(KeyEvent(mods .. name)) then
    return kAccepted
  end
  return kRejected
end

return { func = func, ignores_caps = ignores_caps, XK_Caps_Lock = XK_Caps_Lock }
