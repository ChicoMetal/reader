-- ~/.hammerspoon/init.lua
-- Lector TTS local: selecciona texto y pulsa un atajo.

local URL = "http://127.0.0.1:8765"
local DEBUG = false   -- ponlo en true para ver trazas en la Console

local function dbg(...)
  if DEBUG then print(...) end
end

-- ---------------------------------------------------------------
-- HTTP
-- ---------------------------------------------------------------
local function post(path, body)
  hs.http.asyncPost(URL .. path, body or "",
    { ["Content-Type"] = "text/plain; charset=utf-8" },
    function(status)
      dbg("POST " .. path .. " -> " .. tostring(status))
      if status ~= 200 then
        hs.alert.show("TTS: servidor no responde (" .. tostring(status) .. ")")
      end
    end)
end

-- ---------------------------------------------------------------
-- Utilidades
-- ---------------------------------------------------------------
-- Algunas apps (Google Docs) devuelven NBSP u otros caracteres invisibles
-- como "selección". Los eliminamos para decidir si hay texto real.
local function stripInvisible(s)
  if not s then return "" end
  s = s:gsub("\194\160", "")               -- NBSP (U+00A0)
  s = s:gsub("\226\128[\128-\138]", "")    -- espacios U+2000-U+200A
  s = s:gsub("\226\128\139", "")           -- zero-width space (U+200B)
  s = s:gsub("\239\187\191", "")           -- BOM (U+FEFF)
  s = s:gsub("[%s%c]", "")
  return s
end

-- Algunas apps solo exponen su árbol de accesibilidad si detectan
-- "tecnología asistiva".
local function wakeAX()
  local app = hs.application.frontmostApplication()
  local ax = app and hs.axuielement.applicationElement(app)
  if ax then
    pcall(function() ax:setAttributeValue("AXEnhancedUserInterface", true) end)
    pcall(function() ax:setAttributeValue("AXManualAccessibility", true) end)
  end
end

-- Fallback: espera a que sueltes los modificadores, copia (menú o Cmd+C),
-- lee el portapapeles y lo restaura.
local function copyFallback(cb)
  local old = hs.pasteboard.getContents()
  local count = hs.pasteboard.changeCount()

  local function waitForRelease(tries)
    local m = hs.eventtap.checkKeyboardModifiers()
    if (m.ctrl or m.alt or m.shift or m.cmd) and tries > 0 then
      hs.timer.doAfter(0.05, function() waitForRelease(tries - 1) end)
      return
    end

    local app = hs.application.frontmostApplication()
    dbg("app frontal:", app and app:name(), app and app:bundleID())

    local ok = app and (app:selectMenuItem({ "Edit", "Copy" })
                     or app:selectMenuItem({ "Edición", "Copiar" }))
    dbg("copia por menú:", ok)
    if not ok then hs.eventtap.keyStroke({ "cmd" }, "c", 0) end

    local function poll(left)
      if hs.pasteboard.changeCount() ~= count then
        local txt = hs.pasteboard.getContents()
        dbg("portapapeles cambió, chars:", txt and #txt)
        if old then hs.pasteboard.setContents(old) end
        cb(txt)
      elseif left > 0 then
        hs.timer.doAfter(0.05, function() poll(left - 1) end)
      else
        dbg("portapapeles NO cambió tras 1 s")
        cb(nil)
      end
    end
    poll(20)
  end

  waitForRelease(20)
end

-- ---------------------------------------------------------------
-- Lectura de la selección
-- `query` es opcional, p. ej. "lang=en" o "lang=es&voice=em_alex"
-- ---------------------------------------------------------------
-- Los navegadores devuelven selectedText() sin saltos de línea (título, números y
-- párrafos pegados: "noticed1Redemptions"); Cmd+C sí conserva la estructura.
local function looksFlattened(s)
  return s ~= nil and #s > 120 and not s:find("\n")
end

local function readSelection(query)
  local path = "/read"
  if query and #query > 0 then path = path .. "?" .. query end

  dbg(">>> readSelection", path)
  wakeAX()
  local el = hs.uielement.focusedElement()
  local txt = el and el:selectedText()
  local clean = stripInvisible(txt)
  dbg("AX selectedText:", txt and #txt or "nil", "| útil:", #clean)

  if #clean > 0 and not looksFlattened(txt) then
    post(path, txt)
  elseif #clean > 0 then
    dbg("AX sin saltos de línea: copiando con Cmd+C para conservar la estructura")
    copyFallback(function(t)
      if t and #stripInvisible(t) > 0 then post(path, t) else post(path, txt) end
    end)
  else
    copyFallback(function(t)
      dbg("fallback copy:", t and #t or "nil")
      if t and #stripInvisible(t) > 0 then
        post(path, t)
      else
        hs.alert.show("Sin selección")
      end
    end)
  end
end

local function changeSpeed(query)
  hs.http.asyncPost(URL .. "/speed?" .. query, "",
    { ["Content-Type"] = "text/plain; charset=utf-8" },
    function(status, body)
      if status == 200 then
        local ok, data = pcall(hs.json.decode, body)
        if ok and data then hs.alert.show(string.format("Velocidad: %.1fx", data.speed), 0.8) end
      else
        hs.alert.show("TTS: servidor no responde (" .. tostring(status) .. ")")
      end
    end)
end

-- ---------------------------------------------------------------
-- Atajos
-- ---------------------------------------------------------------
-- Leer selección
hs.hotkey.bind({ "ctrl", "alt" }, "s", function() readSelection() end)                         -- idioma automático (rápido)
hs.hotkey.bind({ "ctrl", "alt" }, "l", function() readSelection("llm=true") end)               -- modo avanzado con LLM (Qwen: AWS, git, código)
hs.hotkey.bind({ "ctrl", "alt" }, "e", function() readSelection("lang=en") end)                -- forzar inglés
hs.hotkey.bind({ "ctrl", "alt" }, "d", function() readSelection("lang=es") end)  -- forzar español (voz ef_dora, ver models.json)
hs.hotkey.bind({ "ctrl", "alt" }, "x", function() readSelection("provider=elevenlabs") end)    -- prueba con ElevenLabs (gasta créditos; ver models.json)

-- Control de reproducción
hs.hotkey.bind({ "ctrl", "alt" }, "p", function() post("/toggle") end)                         -- pausar / reanudar
hs.hotkey.bind({ "ctrl", "alt", "shift" }, "s", function() post("/stop") end)                  -- detener

hs.hotkey.bind({ "ctrl", "alt" }, "up",   function() changeSpeed("delta=0.1") end)    -- más rápido
hs.hotkey.bind({ "ctrl", "alt" }, "down", function() changeSpeed("delta=-0.1") end)   -- más lento
hs.hotkey.bind({ "ctrl", "alt" }, "0",    function() changeSpeed("value=1.0") end)    -- velocidad normal

hs.alert.show("TTS: config cargada")