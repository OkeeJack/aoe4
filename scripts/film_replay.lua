-- Filming rule for scripts/film_replay.py. Set FM_ID, FM_T, FM_PATH {{t,x,z},...}, FM_ZOOM, FM_RATE, FM_UI, then FM_Go().
function FM_Rate(r) local f = Game_SetSimRate or Misc_SetSimRate f(r) end
function FM_At(t)
  local p, a = FM_PATH, FM_PATH[1]
  if t <= a[1] then return a[2], a[3] end
  for i = 2, #p do
    local b = p[i]
    if t <= b[1] then
      local k = (t - a[1]) / (b[1] - a[1])
      return a[2] + (b[2] - a[2]) * k, a[3] + (b[3] - a[3]) * k
    end
    a = b
  end
  return a[2], a[3]
end
function FM_Cam(t)
  local x, z = FM_At(t)
  Camera_MoveTo(Util_ScarPos(x, z))
end
function FM_Step()
  local t = World_GetGameTime()
  if FM_PHASE == 1 and t >= FM_BEAT then FM_BEAT = t + 30 print("R|FILM|BEAT|" .. t) end
  if FM_PHASE == 1 and t >= FM_T - 2 then
    FM_PHASE = 2
    FM_Rate(FM_RATE)
    pcall(FOW_UIRevealAll)
    pcall(Camera_ResetRotation)
    pcall(Camera_SetZoomDist, FM_ZOOM)
    pcall(Taskbar_SetVisibility, FM_UI)
    FM_Cam(t)
  elseif FM_PHASE == 2 and t >= FM_T then
    FM_PHASE = 3
    print("R|FILM|AT|" .. FM_ID .. "|" .. string.format("%.2f", t))
  elseif FM_PHASE >= 3 then   -- every tick, so nothing can move the view
    if FM_PHASE == 3 and t >= FM_END then FM_PHASE = 4 print("R|FILM|END|" .. FM_ID .. "|"..t) end
    FM_Cam(t)
  end
end
-- Instructions come from film_cmd.lua next to this file; each one carries a new FM_SEQ. Not read while fast-forwarding.
function FM_Poll()
  if FM_PHASE >= 1 and FM_PHASE <= 3 then return end
  local f = loadfile(FM_DIR .. "film_cmd.lua")
  if f then f() end
end
function FM_Tick()
  local ok, e = pcall(FM_Step)
  if ok then ok, e = pcall(FM_Poll) end
  if not ok then print("R|FILM|ERR|" .. tostring(e)) end
end
function FM_Go() FM_PHASE = 1 FM_BEAT = 0 FM_Rate(1000) end
if not FM_ON then FM_ON = true FM_PHASE = 0 FM_SEQ = 0 Rule_AddInterval(FM_Tick, 0.125) end
print("R|FILM|READY")
