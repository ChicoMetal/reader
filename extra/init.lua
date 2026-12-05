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

-- ---------------------------------------------------------------
-- Formato HTML (opcional). Ctrl+Alt+H lo activa/desactiva y se recuerda entre reinicios.
-- Activado: se copia con Cmd+C y se envía el HTML del portapapeles a /read_html para
-- conservar la estructura de la web (títulos, listas, párrafos). Sin HTML: texto normal.
-- ---------------------------------------------------------------
local HTML_KEY = "reader.htmlMode"
local htmlMode = hs.settings.get(HTML_KEY) == true

local function readClipboardHTML()
  local ok, html = pcall(hs.pasteboard.readDataForUTI, "public.html")
  if not (ok and html and #html > 0) then
    ok, html = pcall(hs.pasteboard.readDataForUTI, nil, "public.html")
  end
  if ok and html and #html > 0 and #html <= 1500000 then return html end
  dbg("sin HTML en el portapapeles (o demasiado grande)")
  return nil
end

local function toggleHtmlMode()
  htmlMode = not htmlMode
  hs.settings.set(HTML_KEY, htmlMode)
  hs.alert.show("Formato HTML: " .. (htmlMode and "ACTIVADO" or "desactivado"), 1.2)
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
        local html = htmlMode and readClipboardHTML() or nil   -- antes de restaurar el portapapeles
        dbg("portapapeles cambió, chars:", txt and #txt, "| html:", html and #html or "no")
        if old then hs.pasteboard.setContents(old) end
        cb(txt, html)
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
  local suffix = (query and #query > 0) and ("?" .. query) or ""
  -- html presente => /read_html (el servidor lo convierte); si no, texto plano en /read
  local function send(txt, html)
    if html then post("/read_html" .. suffix, html) else post("/read" .. suffix, txt) end
  end

  dbg(">>> readSelection", suffix, "| modo HTML:", htmlMode)
  wakeAX()
  local el = hs.uielement.focusedElement()
  local txt = el and el:selectedText()
  local clean = stripInvisible(txt)
  dbg("AX selectedText:", txt and #txt or "nil", "| útil:", #clean)

  if htmlMode then
    -- Siempre se copia: el HTML solo está en el portapapeles, no en el árbol de accesibilidad
    copyFallback(function(t, html)
      if html or (t and #stripInvisible(t) > 0) then
        send(t, html)
      elseif #clean > 0 then
        send(txt)
      else
        hs.alert.show("Sin selección")
      end
    end)
  elseif #clean > 0 and not looksFlattened(txt) then
    send(txt)
  elseif #clean > 0 then
    dbg("AX sin saltos de línea: copiando con Cmd+C para conservar la estructura")
    copyFallback(function(t)
      if t and #stripInvisible(t) > 0 then send(t) else send(txt) end
    end)
  else
    copyFallback(function(t)
      dbg("fallback copy:", t and #t or "nil")
      if t and #stripInvisible(t) > 0 then
        send(t)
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

hs.hotkey.bind({ "ctrl", "alt" }, "h", toggleHtmlMode)                                          -- activar/desactivar formato HTML

-- Control de reproducción
hs.hotkey.bind({ "ctrl", "alt" }, "p", function() post("/toggle") end)                         -- pausar / reanudar
hs.hotkey.bind({ "ctrl", "alt", "shift" }, "s", function() post("/stop") end)                  -- detener

hs.hotkey.bind({ "ctrl", "alt" }, "up",   function() changeSpeed("delta=0.1") end)    -- más rápido
hs.hotkey.bind({ "ctrl", "alt" }, "down", function() changeSpeed("delta=-0.1") end)   -- más lento
hs.hotkey.bind({ "ctrl", "alt" }, "0",    function() changeSpeed("value=1.0") end)    -- velocidad normal

hs.alert.show("TTS: config cargada (HTML: " .. (htmlMode and "ON" or "off") .. ")")