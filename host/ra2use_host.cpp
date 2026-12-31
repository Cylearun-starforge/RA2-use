// Standalone Syringe + YRpp Control DLL for RA2-use (YR 1.001, x86).
//
// Static linkage keeps the executor's UTF-16 QA marker in the DLL.
// Activation requires the run directory variable named by RU_BuildMarker().

#ifndef SYR_VER
#define SYR_VER 2
#endif
#ifndef NOMINMAX
#define NOMINMAX
#endif
#ifndef _CRT_SECURE_NO_WARNINGS
#define _CRT_SECURE_NO_WARNINGS
#endif

#pragma warning(push, 0)
#include <Syringe.h>
#include <YRPP.h>
#include <Helpers/Cast.h>
#include <WWKeyboardClass.h>
#include <WWMouseClass.h>
#include <StaticInits.cpp>
#pragma warning(pop)

#include "../executor/ra2use_session.h"

#include <TlHelp32.h>

#include <atomic>
#include <cstdio>
#include <cstring>
#include <string>
#include <vector>

namespace {

constexpr unsigned int kRetailCRC = 0x54CC0A13u;
constexpr unsigned int kLargeAddressAwareCRC = 0x89B510CEu;
constexpr DWORD kExpectedExeSize = 0x497110u;
constexpr DWORD kExpectedExeTimestamp = 0x3BDF544Eu;

bool isOwnedGameWindow(HWND hwnd) {
    if (!hwnd || !IsWindow(hwnd)) return false;
    DWORD wndPid = 0;
    return GetWindowThreadProcessId(hwnd, &wndPid) == GetCurrentThreadId() &&
           wndPid == GetCurrentProcessId();
}

LRESULT CALLBACK qaWndProc(HWND hwnd, UINT msg, WPARAM wParam, LPARAM lParam);

struct HostRuntime {
    bool envChecked = false;
    bool qaEnabled = false;
    bool logDirCreated = false;
    bool waitingLogged = false;
    bool skirmishLogged = false;
    bool openAttempted = false;
    bool focusRestoreLogged = false;
    HWND restoreHwnd = nullptr;
    HWND subclassedHwnd = nullptr;
    WNDPROC origWndProc = nullptr;
    // The cursor refresh runs independently of the game thread. It only
    // needs to know whether the engine owns virtual coordinates.
    std::atomic_bool virtualInput{false};
    BYTE held[256]{};
    RU_Session* session = nullptr;
    RU_Run* run = nullptr;
    RU_Result lastResult{};

    std::vector<RU_Unit> owned;
    std::vector<RU_UnitState> units;
    std::vector<RU_Superweapon> superweapons;
    std::vector<RU_Unit> selected;
    std::vector<RU_Target> visible;
    std::vector<RU_Build> build;
    RU_Observation observation{};

    void checkEnv() {
        if (envChecked) return;
        envChecked = true;
        wchar_t root[512]{};
        const DWORD n = GetEnvironmentVariableW(RU_BuildMarker(), root, 512);
        qaEnabled = (n > 0 && n < 512);
        if (qaEnabled) {
            wchar_t restoreBuf[32]{};
            const DWORD rn = GetEnvironmentVariableW(L"RA2USE_RESTORE_HWND", restoreBuf, 32);
            if (rn > 0 && rn < 32) {
                unsigned long long val = 0;
                bool ok = true;
                for (DWORD i = 0; i < rn; ++i) {
                    if (restoreBuf[i] < L'0' || restoreBuf[i] > L'9') {
                        ok = false;
                        break;
                    }
                    val = val * 10 + unsigned(restoreBuf[i] - L'0');
                }
                if (ok && val > 0) {
                    restoreHwnd = reinterpret_cast<HWND>(static_cast<uintptr_t>(val));
                }
            }
        }
        lastResult.size = sizeof(RU_Result);
    }

    bool activeQa() {
        checkEnv();
        return qaEnabled;
    }

    bool isOpen() const { return session != nullptr || run != nullptr; }

    void ensureSubclassed(HWND hwnd) {
        if (subclassedHwnd == hwnd && origWndProc != nullptr) return;
        unsubclassWindow();
        if (!isOwnedGameWindow(hwnd)) return;
        const LONG_PTR prev = SetWindowLongPtrA(hwnd, GWLP_WNDPROC, reinterpret_cast<LONG_PTR>(&qaWndProc));
        if (prev != 0) {
            subclassedHwnd = hwnd;
            origWndProc = reinterpret_cast<WNDPROC>(prev);
            virtualInput = isOpen() && lastResult.active != 0;
        }
    }

    void unsubclassWindow() {
        if (virtualInput.exchange(false)) {
            auto* keyboard = WWKeyboardClass::Instance;
            for (int key = 1; key < 256; ++key) {
                if (held[key] && keyboard) keyboard->KeyState[key] = 0;
                held[key] = 0;
            }
        }
        if (origWndProc && isOwnedGameWindow(subclassedHwnd)) {
            const LONG_PTR cur = GetWindowLongPtrA(subclassedHwnd, GWLP_WNDPROC);
            if (cur == reinterpret_cast<LONG_PTR>(&qaWndProc)) {
                SetWindowLongPtrA(subclassedHwnd, GWLP_WNDPROC, reinterpret_cast<LONG_PTR>(origWndProc));
            }
        }
        subclassedHwnd = nullptr;
        origWndProc = nullptr;
    }

    void closeRuns() {
        unsubclassWindow();
        if (session) {
            RU_SessionClose(session);
            session = nullptr;
        }
        if (run) {
            RU_RunClose(run);
            run = nullptr;
        }
        lastResult = RU_Result{};
        lastResult.size = sizeof(RU_Result);
    }
} g_rt;

bool isHardwareInputMessage(UINT msg) {
    switch (msg) {
    case WM_MOUSEMOVE:
    case WM_LBUTTONDOWN:
    case WM_LBUTTONUP:
    case WM_LBUTTONDBLCLK:
    case WM_RBUTTONDOWN:
    case WM_RBUTTONUP:
    case WM_RBUTTONDBLCLK:
    case WM_MBUTTONDOWN:
    case WM_MBUTTONUP:
    case WM_MBUTTONDBLCLK:
    case WM_MOUSEWHEEL:
    case WM_XBUTTONDOWN:
    case WM_XBUTTONUP:
    case WM_XBUTTONDBLCLK:
#ifdef WM_MOUSEHWHEEL
    case WM_MOUSEHWHEEL:
#endif
    case WM_KEYDOWN:
    case WM_KEYUP:
    case WM_CHAR:
    case WM_DEADCHAR:
    case WM_SYSKEYDOWN:
    case WM_SYSKEYUP:
    case WM_SYSCHAR:
    case WM_SYSDEADCHAR:
        return true;
    default:
        return false;
    }
}

// The marker belongs to just this call. A real input message dispatched
// reentrantly by a mod still comes through qaWndProc and is discarded.
enum class Origin { Window, Executor };

LRESULT dispatch(HWND hwnd, UINT msg, WPARAM wParam, LPARAM lParam, Origin origin) {
    const WNDPROC prev = g_rt.origWndProc;
    if (msg == WM_NCDESTROY) {
        g_rt.unsubclassWindow();
        return prev ? CallWindowProcA(prev, hwnd, msg, wParam, lParam)
                    : DefWindowProcA(hwnd, msg, wParam, lParam);
    }
    if (origin == Origin::Window && g_rt.virtualInput && isHardwareInputMessage(msg)) {
        return 0;
    }
    return prev ? CallWindowProcA(prev, hwnd, msg, wParam, lParam)
                : DefWindowProcA(hwnd, msg, wParam, lParam);
}

LRESULT CALLBACK qaWndProc(HWND hwnd, UINT msg, WPARAM wParam, LPARAM lParam) {
    return dispatch(hwnd, msg, wParam, lParam, Origin::Window);
}

void writeLogLine(const char* text) {
    if (!g_rt.activeQa() || !text) return;
    if (!g_rt.logDirCreated) {
        CreateDirectoryW(L"RA2Use", nullptr);
        g_rt.logDirCreated = true;
    }
    HANDLE h = CreateFileW(L"RA2Use\\RA2Use.log", FILE_APPEND_DATA, FILE_SHARE_READ | FILE_SHARE_WRITE,
                           nullptr, OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (h == INVALID_HANDLE_VALUE) return;
    char buf[1024];
    const int frame = Unsorted::CurrentFrame;
    const unsigned long long ms = GetTickCount64();
    const int len = std::snprintf(buf, sizeof(buf), "native frame=%d ms=%llu %s\r\n", frame, ms, text);
    if (len > 0) {
        const DWORD toWrite = len < int(sizeof(buf)) ? DWORD(len) : DWORD(sizeof(buf) - 1);
        DWORD written = 0;
        WriteFile(h, buf, toWrite, &written, nullptr);
    }
    CloseHandle(h);
}

// Some Syringe versions log the exception address but not image load ranges.
// Save this process's basenames and mapped sizes once, before the first Action.
void traceModules() {
    HANDLE snapshot = CreateToolhelp32Snapshot(TH32CS_SNAPMODULE, GetCurrentProcessId());
    if (snapshot == INVALID_HANDLE_VALUE) return;
    MODULEENTRY32W entry{};
    entry.dwSize = sizeof(entry);
    for (BOOL ok = Module32FirstW(snapshot, &entry); ok; ok = Module32NextW(snapshot, &entry)) {
        char name[768];
        if (!WideCharToMultiByte(CP_UTF8, 0, entry.szModule, -1, name, sizeof(name), nullptr, nullptr)) continue;
        // Preserve ordinary and legacy basenames verbatim. Mark escaped names explicitly
        // so a filename such as "patch dump=x.dll" cannot introduce Trace fields.
        std::string encoded;
        for (const char* p = name; *p; ++p) {
            const auto c = static_cast<unsigned char>(*p);
            if (c <= ' ' || c == '=' || c == '%') {
                constexpr char hex[] = "0123456789ABCDEF";
                encoded += '%';
                encoded += hex[c >> 4];
                encoded += hex[c & 15];
            } else {
                encoded += *p;
            }
        }
        char line[864];
        std::snprintf(line, sizeof(line), "qa module base=0x%08lX size=0x%08lX name%s=%s",
                      reinterpret_cast<DWORD>(entry.modBaseAddr), entry.modBaseSize,
                      encoded == name ? "" : "_pct", encoded.c_str());
        writeLogLine(line);
    }
    CloseHandle(snapshot);
}

bool isSinglePlayer() {
    return SessionClass::IsSkirmish() && HouseClass::CurrentPlayer != nullptr &&
           !HouseClass::IsCurrentPlayerObserver() && ScenarioClass::Instance != nullptr;
}

bool isInputAllowed() {
    return isSinglePlayer() && DSurface::Composite != nullptr && WWMouseClass::Instance != nullptr &&
           WWKeyboardClass::Instance != nullptr && g_rt.virtualInput &&
           !ScenarioClass::Instance->IsGamePaused && !ScenarioClass::Instance->UserInputLocked &&
           !MessageListClass::Instance.HasEditFocus();
}

bool isLiveOnMap(const TechnoClass* obj) {
    if (!obj || !obj->IsAlive || obj->InLimbo || !obj->IsOnMap || obj->Health <= 0) return false;
    const ObjectTypeClass* t = obj->GetType();
    return t != nullptr && t->ID[0] != '\0' && obj->UniqueID > 0 && obj->UniqueID <= 0x7FFFFFFFu;
}

bool isVisibleToPlayer(TechnoClass* obj, HouseClass* player, RU_Target* outTarget) {
    if (!isLiveOnMap(obj) || !player || obj->Owner == player) return false;
    const ObjectTypeClass* rawType = obj->GetType();
    const TechnoTypeClass* techType = obj->GetTechnoType();
    if (techType && techType->Invisible) return false;

    const CellStruct coords = obj->GetMapCoords();
    if (!MapClass::Instance.IsWithinUsableArea(coords, true)) return false;
    CellClass* cell = MapClass::Instance.TryGetCellAt(coords);
    if (!cell || cell->IsShrouded() || cell->IsFogged()) return false;

    if (obj->WhatAmI() == AbstractType::Building) {
        if (static_cast<BuildingClass*>(obj)->IsFogged) return false;
    }

    if (!obj->IsSurfaced()) return false;

    const VisualType vis = obj->VisualCharacter(VARIANT_FALSE, player);
    if (vis == VisualType::Hidden) return false;
    if (obj->CloakState != CloakState::Uncloaked && !obj->IsSensorVisibleToHouse(player)) return false;

    if (outTarget) {
        const ObjectTypeClass* shownType = rawType;
        HouseClass* shownHouse = obj->Owner;
        if (obj->IsDisguised() && !obj->IsClearlyVisibleTo(player)) {
            const bool againstAllies = obj->Owner && player->IsAlliedWith(obj->Owner);
            shownType = obj->GetDisguise(againstAllies);
            shownHouse = obj->GetDisguiseHouse(againstAllies);
            // A missing disguise must never fall back to the real identity or strength.
            if (!shownType || !shownType->ID[0] || shownType->Strength <= 0) return false;
        }

        int side = RU_SIDE_ENEMY;
        if (!shownHouse || shownHouse->IsNeutral()) {
            side = RU_SIDE_NEUTRAL;
        } else if (shownHouse == player || player->IsAlliedWith(shownHouse)) {
            side = RU_SIDE_ALLY;
        }

        const int rawMax = rawType->Strength > 0 ? rawType->Strength : 1;
        const int shownMax = shownType->Strength > 0 ? shownType->Strength : 1;
        int shownHp = obj->Health;
        if (shownMax != rawMax) {
            shownHp = int((long long(obj->Health) * shownMax) / rawMax);
            if (shownHp <= 0 && obj->Health > 0) shownHp = 1;
        }

        RU_Target t{};
        t.id = int(obj->UniqueID);
        t.health = shownHp;
        t.strength = shownMax;
        strncpy_s(t.type, shownType->ID, _TRUNCATE);
        t.x = coords.X;
        t.y = coords.Y;
        t.side = side;
        *outTarget = t;
    }
    return true;
}

int computeFactoryState(HouseClass* player, TechnoTypeClass* pType) {
    const bool isBuilding = (pType->WhatAmI() == AbstractType::BuildingType);
    for (int i = 0; i < FactoryClass::Array.Count; ++i) {
        const FactoryClass* f = FactoryClass::Array.Items[i];
        if (!f || f->Owner != player) continue;
        if (f->Object && f->Object->GetType() == pType) {
            return (isBuilding && f->IsDone()) ? RU_BUILD_READY : RU_BUILD_PRODUCING;
        }
        if (f->CountTotal(pType) > 0) {
            return RU_BUILD_PRODUCING;
        }
    }
    return -1;
}

struct BuildableEntry {
    TechnoTypeClass* technoType = nullptr;
    AbstractType itemType = AbstractType::None;
    int itemIndex = -1;
    int buildState = RU_BUILD_AVAILABLE;
};

template <typename ArrayT>
void collectBuildableArray(HouseClass* player, const ArrayT& arr, AbstractType absType,
                           std::vector<BuildableEntry>& out) {
    for (int i = 0; i < arr.Count; ++i) {
        TechnoTypeClass* pType = arr.Items[i];
        if (!pType || !pType->ID[0]) continue;
        int state = computeFactoryState(player, pType);
        if (state < 0) {
            if (player->CanBuild(pType, false, false) != CanBuildResult::Buildable) {
                continue;
            }
            state = RU_BUILD_AVAILABLE;
        }
        BuildableEntry e{};
        e.technoType = pType;
        e.itemType = absType;
        e.itemIndex = i;
        e.buildState = state;
        out.push_back(e);
    }
}

void enumerateSidebarOffers(HouseClass* player, std::vector<BuildableEntry>& out) {
    out.clear();
    if (!player) return;
    // Ares 3.0p1 replaces StripClass::Cameos[75] with an Ares-internal dynamic vector,
    // so we query the exact engine source of truth (0x445730 + FactoryClass::Array).
    collectBuildableArray(player, BuildingTypeClass::Array, AbstractType::BuildingType, out);
    collectBuildableArray(player, InfantryTypeClass::Array, AbstractType::InfantryType, out);
    collectBuildableArray(player, UnitTypeClass::Array, AbstractType::UnitType, out);
    collectBuildableArray(player, AircraftTypeClass::Array, AbstractType::AircraftType, out);
}

bool findSidebarCameo(HouseClass* player, const char* typeId, BuildableEntry* out) {
    if (!player || !typeId || !typeId[0]) return false;
    std::vector<BuildableEntry> offers;
    enumerateSidebarOffers(player, offers);
    for (const BuildableEntry& e : offers) {
        if (_stricmp(e.technoType->ID, typeId) == 0) {
            if (out) *out = e;
            return true;
        }
    }
    return false;
}

RU_Viewport tacticalViewport() {
    const auto& view = DSurface::ViewBounds;
    if (!TacticalClass::Instance || view.Width <= 0 || view.Height <= 0) return {};
    auto cell = [&](int x, int y) {
        const Point2D client{view.X + x, view.Y + y};
        const CellStruct pos = CellClass::Coord2Cell(TacticalClass::Instance->ClientToCoords(client));
        return RU_Cell{pos.X, pos.Y};
    };
    return {view.Width, view.Height, cell(0, 0), cell(view.Width - 1, view.Height - 1),
            cell(view.Width / 2, view.Height / 2)};
}

RU_UnitState ownState(TechnoClass* obj) {
    // Names in YRpp Mission order. Only objects, never map cells, have target IDs in state.
    static constexpr const char* names[] = {
        "Sleep", "Attack", "Move", "QMove", "Retreat", "Guard", "Sticky", "Enter", "Capture", "Eaten",
        "Harvest", "Area_Guard", "Return", "Stop", "Ambush", "Hunt", "Unload", "Sabotage", "Construction",
        "Selling", "Repair", "Rescue", "Missile", "Harmless", "Open", "Patrol", "ParadropApproach",
        "ParadropOverfly", "Wait", "AttackMove", "SpyplaneApproach", "SpyplaneOverfly"
    };
    static_assert(_countof(names) == int(Mission::SpyplaneOverfly) + 1);
    RU_UnitState state{};
    const int mission = int(obj->CurrentMission);
    strncpy_s(state.mission, unsigned(mission) < _countof(names) ? names[mission] : "None", _TRUNCATE);
    AbstractClass* target = obj->Target;
    if (!target && obj->CurrentMission == Mission::Area_Guard) target = obj->ArchiveTarget;
    if (!target && obj->CurrentMission == Mission::Move) {
        if (auto* foot = abstract_cast<FootClass*>(obj)) target = foot->Destination;
    }
    if (const auto* unit = abstract_cast<TechnoClass*>(target)) state.targetId = int(unit->UniqueID);
    state.veterancy = obj->Veterancy.IsElite() ? RU_RANK_ELITE :
                      obj->Veterancy.IsVeteran() ? RU_RANK_VETERAN : RU_RANK_ROOKIE;
    const auto* type = obj->GetTechnoType();
    state.ammo = type && type->Ammo > 0 ? obj->Ammo : -1;
    state.group = obj->Group >= 0 && obj->Group <= 9 ? obj->Group : -1;
    return state;
}

void fillSnapshot(RU_Snapshot& snap) {
    snap = RU_Snapshot{};
    snap.size = sizeof(RU_Snapshot);
    snap.frame = Unsorted::CurrentFrame;
    snap.singlePlayer = isSinglePlayer() ? 1 : 0;
    snap.inputAllowed = isInputAllowed() ? 1 : 0;
    // Pixel Actions can reach the sidebar too. Map projections still use the tactical view.
    snap.viewWidth = DSurface::WindowBounds.Width;
    snap.viewHeight = DSurface::WindowBounds.Height;
    snap.focus = (Game::hWnd && GetForegroundWindow() == Game::hWnd) ? RU_FOCUS_FOREGROUND : RU_FOCUS_BACKGROUND;

    g_rt.owned.clear();
    g_rt.units.clear();
    g_rt.superweapons.clear();
    g_rt.selected.clear();
    g_rt.visible.clear();
    g_rt.build.clear();

    if (!snap.singlePlayer) return;

    HouseClass* player = HouseClass::CurrentPlayer;
    snap.money = int(player->Available_Money());
    auto& state = g_rt.observation;
    state.size = sizeof state;
    state.power = {player->PowerOutput, player->PowerDrain, player->HasLowPower() || player->PowerBlackoutTimer.InProgress()};
    state.viewport = tacticalViewport();
    snap.observation = &state;
    for (auto* sw : player->Supers) {
        if (!sw || sw->Owner != player || !sw->IsPresent || !sw->Type || !sw->Type->ID[0]) continue;
        RU_Superweapon weapon{};
        strncpy_s(weapon.type, sw->Type->ID, _TRUNCATE);
        weapon.left = sw->RechargeTimer.GetTimeLeft();
        weapon.recharge = sw->GetRechargeTime();
        weapon.ready = sw->IsReady && !sw->IsSuspended && sw->CanFire();
        g_rt.superweapons.push_back(weapon);
    }
    state.superweapons = g_rt.superweapons.data();
    state.superweaponCount = int(g_rt.superweapons.size());

    for (int i = 0; i < TechnoClass::Array.Count; ++i) {
        TechnoClass* obj = TechnoClass::Array.Items[i];
        if (!isLiveOnMap(obj)) continue;
        const ObjectTypeClass* rawType = obj->GetType();
        const CellStruct c = obj->GetMapCoords();

        RU_Unit u{};
        u.id = int(obj->UniqueID);
        u.health = obj->Health;
        u.strength = rawType->Strength;
        strncpy_s(u.type, rawType->ID, _TRUNCATE);
        u.x = c.X;
        u.y = c.Y;

        if (obj->Owner == player) {
            g_rt.owned.push_back(u);
            g_rt.units.push_back(ownState(obj));
            if (obj->IsSelected) {
                g_rt.selected.push_back(u);
            }
        } else {
            RU_Target tgt{};
            if (isVisibleToPlayer(obj, player, &tgt)) {
                g_rt.visible.push_back(tgt);
                if (obj->IsSelected) {
                    RU_Unit su{};
                    su.id = tgt.id;
                    su.health = tgt.health;
                    su.strength = tgt.strength;
                    strncpy_s(su.type, tgt.type, _TRUNCATE);
                    su.x = tgt.x;
                    su.y = tgt.y;
                    g_rt.selected.push_back(su);
                }
            }
        }
    }

    std::vector<BuildableEntry> offers;
    enumerateSidebarOffers(player, offers);
    for (const BuildableEntry& e : offers) {
        RU_Build b{};
        strncpy_s(b.type, e.technoType->ID, _TRUNCATE);
        b.state = e.buildState;
        g_rt.build.push_back(b);
    }

    snap.owned = g_rt.owned.empty() ? nullptr : g_rt.owned.data();
    state.units = g_rt.units.data();
    snap.ownedCount = int(g_rt.owned.size());
    snap.selected = g_rt.selected.empty() ? nullptr : g_rt.selected.data();
    snap.selectedCount = int(g_rt.selected.size());
    snap.visible = g_rt.visible.empty() ? nullptr : g_rt.visible.data();
    snap.visibleCount = int(g_rt.visible.size());
    snap.build = g_rt.build.empty() ? nullptr : g_rt.build.data();
    snap.buildCount = int(g_rt.build.size());
}

TechnoClass* findLiveTechnoById(int id) {
    if (id <= 0) return nullptr;
    for (int i = 0; i < TechnoClass::Array.Count; ++i) {
        TechnoClass* obj = TechnoClass::Array.Items[i];
        if (isLiveOnMap(obj) && int(obj->UniqueID) == id) return obj;
    }
    return nullptr;
}

bool gatherOwnedSelection(HouseClass* player, std::vector<TechnoClass*>& out, int& errCode) {
    out.clear();
    errCode = RU_ORDER_REFUSED;
    for (int i = 0; i < TechnoClass::Array.Count; ++i) {
        TechnoClass* obj = TechnoClass::Array.Items[i];
        if (!isLiveOnMap(obj) || !obj->IsSelected) continue;
        if (obj->Owner != player) {
            errCode = RU_ORDER_NOT_OWNED;
            return false;
        }
        out.push_back(obj);
    }
    return !out.empty();
}

// ---- RU_Host callbacks ----

void __cdecl cbTrace(void*, const char* text) {
    writeLogLine(text);
}

int __cdecl cbSelectUnits(void*, const int* ids, int count, int add) {
    if (!isSinglePlayer() || !ids || count <= 0 || count > RU_MAX_IDS) return 0;
    HouseClass* player = HouseClass::CurrentPlayer;
    TechnoClass* units[RU_MAX_IDS]{};
    for (int i = 0; i < count; ++i) {
        TechnoClass* obj = findLiveTechnoById(ids[i]);
        if (!obj || obj->Owner != player) return 0;
        if (!obj->IsSelected && !obj->CanBeSelectedNow()) return 0;
        units[i] = obj;
    }
    if (!add) {
        MapClass::UnselectAll();
    }
    for (int i = 0; i < count; ++i) {
        if (!units[i]->IsSelected) {
            units[i]->Select();
        }
        if (!units[i]->IsSelected) return -1;
    }
    return 1;
}

int __cdecl cbSelect(void* user, int id) {
    return cbSelectUnits(user, &id, 1, 0);
}

#include "rts.inl"

int __cdecl cbProject(void*, int cellX, int cellY, RU_Projection* out) {
    if (!isSinglePlayer() || !TacticalClass::Instance || !out) return 0;
    CellClass* cell = nullptr;
    const int status = visibleCell(cellX, cellY, cell);
    if (status != RU_ORDER_ACCEPTED) return status == RU_ORDER_NOT_VISIBLE ? -1 : 0;

    const CoordStruct world = cell->GetCoordsWithBridge();
    auto [pt, visible] = TacticalClass::Instance->CoordsToClient(world);
    if (!visible) return 0;
    if (pt.X < 0 || pt.Y < DSurface::ViewBounds.Y ||
        pt.X >= DSurface::ViewBounds.Width || pt.Y >= DSurface::ViewBounds.Height) {
        return 0;
    }

    out->pointerX = pt.X;
    out->pointerY = pt.Y;

    Point2D rel{pt.X - DSurface::ViewBounds.X, pt.Y - DSurface::ViewBounds.Y};
    CellStruct pickedCell{};
    CoordStruct pickedCoords{};
    ObjectClass* pickedObj = nullptr;
    BYTE b1 = 0, b2 = 0;
    if (!DisplayClass::Instance.ProcessClickCoords(&rel, &pickedCell, &pickedCoords, &pickedObj, &b1, &b2)) {
        return -1;
    }
    CellClass* actualCell = nullptr;
    if (visibleCell(pickedCell.X, pickedCell.Y, actualCell) != RU_ORDER_ACCEPTED) return -1;

    out->cellX = pickedCell.X;
    out->cellY = pickedCell.Y;
    return 1;
}

int __cdecl cbQueueExit(void*) {
    if (!isSinglePlayer()) return 0;
    const int house = HouseClass::CurrentPlayer->ArrayIndex;
    return EventClass::OutList.Add(EventClass(house, EventType::Exit)) ? 1 : 0;
}

int __cdecl cbOrderMove(void*, int cellX, int cellY) {
    if (!isSinglePlayer()) return RU_ORDER_REFUSED;
    HouseClass* player = HouseClass::CurrentPlayer;

    std::vector<TechnoClass*> sel;
    int err = RU_ORDER_REFUSED;
    if (!gatherOwnedSelection(player, sel, err)) return err;

    CellClass* cell = nullptr;
    const int status = visibleCell(cellX, cellY, cell);
    if (status != RU_ORDER_ACCEPTED) return status;
    CellStruct dest{short(cellX), short(cellY)};

    bool anyIssued = false;
    for (TechnoClass* obj : sel) {
        const Action act = obj->MouseOverCell(&dest, false, false);
        if (act == Action::Move && obj->CellClickedAction(Action::Move, &dest, &dest, false)) {
            anyIssued = true;
        }
    }
    return anyIssued ? RU_ORDER_ACCEPTED : RU_ORDER_REFUSED;
}

int __cdecl cbOrderAttack(void*, int targetId) {
    if (!isSinglePlayer()) return RU_ORDER_REFUSED;
    HouseClass* player = HouseClass::CurrentPlayer;

    std::vector<TechnoClass*> sel;
    int err = RU_ORDER_REFUSED;
    if (!gatherOwnedSelection(player, sel, err)) return err;

    TechnoClass* target = findLiveTechnoById(targetId);
    if (!target) return RU_ORDER_NOT_VISIBLE;
    if (target->Owner == player) return RU_ORDER_REFUSED;
    if (!isVisibleToPlayer(target, player, nullptr)) return RU_ORDER_NOT_VISIBLE;

    bool anyIssued = false;
    for (TechnoClass* obj : sel) {
        Action act = obj->MouseOverObject(target, false);
        if (act != Action::Attack && act != Action::AreaAttack) {
            act = obj->MouseOverObject(target, true);
        }
        if ((act == Action::Attack || act == Action::AreaAttack) &&
            obj->ObjectClickedAction(act, target, false)) {
            anyIssued = true;
        }
    }
    return anyIssued ? RU_ORDER_ACCEPTED : RU_ORDER_REFUSED;
}

int __cdecl cbProduce(void*, const char* type) {
    if (!isSinglePlayer() || !type || !type[0]) return RU_ORDER_REFUSED;
    HouseClass* player = HouseClass::CurrentPlayer;

    BuildableEntry entry{};
    if (!findSidebarCameo(player, type, &entry) || !entry.technoType) return RU_ORDER_REFUSED;
    TechnoTypeClass* pType = entry.technoType;

    if (player->CanBuild(pType, false, false) != CanBuildResult::Buildable) return RU_ORDER_REFUSED;
    if (player->Available_Money() <= 0) return RU_ORDER_REFUSED;

    // For buildings, refuse if the corresponding building factory (main vs defense) is already busy or holding a completed building.
    if (pType->WhatAmI() == AbstractType::BuildingType) {
        auto* reqBld = static_cast<BuildingTypeClass*>(pType);
        const bool reqCombat = (reqBld->BuildCat == BuildCat::Combat);
        for (int i = 0; i < FactoryClass::Array.Count; ++i) {
            const FactoryClass* f = FactoryClass::Array.Items[i];
            if (!f || f->Owner != player || !f->Object) continue;
            ObjectTypeClass* objType = f->Object->GetType();
            if (!objType || objType->WhatAmI() != AbstractType::BuildingType) continue;
            auto* otherBld = static_cast<BuildingTypeClass*>(objType);
            if ((otherBld->BuildCat == BuildCat::Combat) == reqCombat) {
                return RU_ORDER_REFUSED;
            }
        }
    }

    EventClass ev(player->ArrayIndex, EventType::Produce, static_cast<int>(entry.itemType),
                  entry.itemIndex, pType->Naval ? TRUE : FALSE);
    return EventClass::OutList.Add(ev) ? RU_ORDER_ACCEPTED : RU_ORDER_REFUSED;
}

BuildingTypeClass* readyBuilding(HouseClass* player, const char* type, BuildableEntry& entry) {
    if (!findSidebarCameo(player, type, &entry) || entry.buildState != RU_BUILD_READY ||
        !entry.technoType || entry.technoType->WhatAmI() != AbstractType::BuildingType) return nullptr;
    return static_cast<BuildingTypeClass*>(entry.technoType);
}

// A grid probe and the actual place order must agree. Never let the result of
// an engine occupancy check reveal anything about a hidden part of a foundation.
int checkPlacement(HouseClass* player, BuildingTypeClass* building, int x, int y) {
    CellClass* cell = nullptr;
    const int base = visibleCell(x, y, cell);
    if (base != RU_ORDER_ACCEPTED) return base;
    CellStruct* foundation = building->GetFoundationData(false);
    if (!foundation) return RU_ORDER_REFUSED;
    for (const CellStruct* f = foundation; f->X != 0x7FFF || f->Y != 0x7FFF; ++f) {
        const int status = visibleCell(x + f->X, y + f->Y, cell);
        if (status != RU_ORDER_ACCEPTED) return status;
    }
    CellStruct topLeft{short(x), short(y)};
    if (!building->CanPlaceHere(&topLeft, player) ||
        !DisplayClass::Instance.PassesProximityCheck(building, player->ArrayIndex, foundation, &topLeft))
        return RU_ORDER_REFUSED;
    return RU_ORDER_ACCEPTED;
}

int __cdecl cbPlace(void*, const char* type, int cellX, int cellY) {
    if (!isSinglePlayer()) return RU_ORDER_REFUSED;
    HouseClass* player = HouseClass::CurrentPlayer;
    BuildableEntry entry{};
    auto* pBld = readyBuilding(player, type, entry);
    if (!pBld) return RU_ORDER_REFUSED;
    const int status = checkPlacement(player, pBld, cellX, cellY);
    if (status != RU_ORDER_ACCEPTED) return status;
    CellStruct topLeft{short(cellX), short(cellY)};
    EventClass ev(player->ArrayIndex, EventType::Place, entry.itemType,
                  entry.itemIndex, pBld->Naval ? 1 : 0, topLeft);
    return EventClass::OutList.Add(ev) ? RU_ORDER_ACCEPTED : RU_ORDER_REFUSED;
}

int __cdecl cbGrid(void*, int x, int y, int radius, const char* type, RU_GridCell* cells) {
    if (!isSinglePlayer() || !cells || radius < 1 || radius > RU_MAX_GRID_RADIUS) return RU_ORDER_REFUSED;
    HouseClass* player = HouseClass::CurrentPlayer;
    BuildableEntry entry{};
    auto* building = type ? readyBuilding(player, type, entry) : nullptr;
    if (type && !building) return RU_ORDER_NOT_READY;
    static constexpr const char* names[] = {"Clear", "Road", "Water", "Rock", "Wall", "Tiberium", "Beach",
                                            "Rough", "Ice", "Railroad", "Tunnel", "Weeds"};
    static_assert(_countof(names) == int(LandType::Weeds) + 1);
    for (int cy = y - radius; cy <= y + radius; ++cy) {
        for (int cx = x - radius; cx <= x + radius; ++cx, ++cells) {
            CellClass* cell = nullptr;
            if (visibleCell(cx, cy, cell) != RU_ORDER_ACCEPTED) continue;
            cells->visible = 1;
            cells->height = cell->Level;
            const unsigned land = unsigned(cell->LandType);
            const bool known = land < _countof(names);
            strncpy_s(cells->land, known ? names[land] : "None", _TRUNCATE);
            cells->passable = known && GroundType::Array[land].Cost[int(SpeedType::Track)] > 0;
            if (cell->GetContainedTiberiumIndex() >= 0) cells->ore = 1 + int(cell->OverlayData);
            if (building) cells->placeable = checkPlacement(player, building, cx, cy) == RU_ORDER_ACCEPTED;
        }
    }
    return RU_ORDER_ACCEPTED;
}

int __cdecl cbDeploy(void*) {
    if (!isSinglePlayer()) return RU_ORDER_REFUSED;
    HouseClass* player = HouseClass::CurrentPlayer;

    std::vector<TechnoClass*> sel;
    int err = RU_ORDER_REFUSED;
    if (!gatherOwnedSelection(player, sel, err)) return err;

    bool anyIssued = false;
    for (TechnoClass* obj : sel) {
        if (!obj->IsControllable()) continue;
        const Action act = obj->MouseOverObject(obj, false);
        if (act != Action::Self_Deploy && !(obj->vt_entry_310() && obj->CanDeploySlashUnload())) {
            continue;
        }
        if (obj->ClickedEvent(EventType::Deploy)) {
            anyIssued = true;
        }
    }
    return anyIssued ? RU_ORDER_ACCEPTED : RU_ORDER_REFUSED;
}

#include "input.inl"

RU_Host makeHost() {
    RU_Host h{};
    h.size = sizeof(RU_Host);
    h.user = nullptr;
    h.trace = cbTrace;
    h.select = cbSelect;
    h.project = cbProject;
    h.queueExit = cbQueueExit;
    h.selectUnits = cbSelectUnits;
    h.orderMove = cbOrderMove;
    h.orderAttack = cbOrderAttack;
    h.produce = cbProduce;
    h.place = cbPlace;
    h.deploy = cbDeploy;
    h.camera = cbCamera;
    h.combat = cbCombat;
    h.group = cbGroup;
    h.building = cbBuilding;
    h.production = cbProduction;
    h.fireSuperweapon = cbFireSuperweapon;
    h.input = cbInput;
    h.grid = cbGrid;
    return h;
}

void drawSimulatedCursor(const RU_Result& r) {
    if (!r.active || !DSurface::Composite) return;
    if (r.pointerX < 0 || r.pointerY < DSurface::ViewBounds.Y ||
        r.pointerX >= DSurface::ViewBounds.Width || r.pointerY >= DSurface::ViewBounds.Height) {
        return;
    }
    const COLORREF color = Drawing::RGB_To_Int(255, 220, 64);
    RectangleStruct horiz{r.pointerX - 4, r.pointerY, 9, 1};
    RectangleStruct vert{r.pointerX, r.pointerY - 4, 1, 9};
    DSurface::Composite->FillRect(&horiz, color);
    DSurface::Composite->FillRect(&vert, color);
}

void restoreStartupFocus(HWND hwnd) {
    if (!g_rt.activeQa() || g_rt.openAttempted || !isOwnedGameWindow(hwnd)) return;
    if (!g_rt.restoreHwnd || g_rt.restoreHwnd == hwnd || !IsWindow(g_rt.restoreHwnd) ||
        IsIconic(g_rt.restoreHwnd)) {
        return;
    }
    if (GetForegroundWindow() == hwnd) {
        SetForegroundWindow(g_rt.restoreHwnd);
        if (GetForegroundWindow() != hwnd && !g_rt.focusRestoreLogged) {
            g_rt.focusRestoreLogged = true;
            writeLogLine("qa startup-focus restored=1");
        }
    }
}

void onPaint() {
    if (!g_rt.activeQa()) return;
    if (!isSinglePlayer()) {
        if (g_rt.isOpen()) g_rt.closeRuns();
        return;
    }

    if (!g_rt.skirmishLogged && DSurface::ViewBounds.Width > 0 && DSurface::ViewBounds.Height > 0) {
        g_rt.skirmishLogged = true;
        char msg[64];
        std::snprintf(msg, sizeof(msg), "skirmish ready %dx%d",
                      DSurface::ViewBounds.Width, DSurface::ViewBounds.Height);
        writeLogLine(msg);
    }

    const HWND hwnd = Game::hWnd;
    const DWORD curPid = GetCurrentProcessId();
    const bool windowOwned = isOwnedGameWindow(hwnd);

    if (!windowOwned) {
        g_rt.unsubclassWindow();
        if (!g_rt.waitingLogged) {
            g_rt.waitingLogged = true;
            writeLogLine("qa waiting for game window");
        }
        return;
    }

    const RU_Host host = makeHost();
    if (!g_rt.openAttempted) {
        restoreStartupFocus(hwnd);
        g_rt.openAttempted = true;
        traceModules();
        const auto wndNum = static_cast<unsigned long long>(reinterpret_cast<uintptr_t>(hwnd));
        g_rt.session = RU_SessionOpen(&host, wndNum, curPid, RU_ABI);
        if (!g_rt.session) {
            g_rt.run = RU_RunOpen(&host, wndNum, curPid, RU_ABI);
        }
        if (g_rt.isOpen()) {
            g_rt.lastResult.active = 1;
            g_rt.ensureSubclassed(hwnd);
        }
    }

    if (!g_rt.isOpen()) return;
    g_rt.ensureSubclassed(hwnd);
    if (!g_rt.virtualInput) return;

    RU_Snapshot snap{};
    fillSnapshot(snap);

    RU_Result res{};
    res.size = sizeof(RU_Result);
    if (g_rt.session) {
        RU_SessionState sstate{sizeof(RU_SessionState), 0};
        if (RU_SessionStep(g_rt.session, &snap, &sstate, &host, &res) != 0) return;
    } else {
        if (RU_RunStep(g_rt.run, &snap, &host, &res) != 0) return;
    }
    g_rt.lastResult = res;

    // Keep the initial pointer and polled keys consistent even on idle paints.
    // The engine's text conversion may clear individual modifier bytes.
    if (res.active && g_rt.virtualInput && WWKeyboardClass::Instance && WWMouseClass::Instance) {
        std::memcpy(WWKeyboardClass::Instance->KeyState, g_rt.held, sizeof g_rt.held);
        syncPointer(res.pointerX, res.pointerY);
    }

    drawSimulatedCursor(res);

    if (res.describe) {
        RU_Snapshot postSnap{};
        fillSnapshot(postSnap);
        if (g_rt.session) {
            RU_SessionDescribe(g_rt.session, &postSnap, &host);
        } else {
            RU_RunDescribe(g_rt.run, &postSnap, &host);
        }
    }

    if (res.closeWindow && hwnd && IsWindow(hwnd)) {
        g_rt.unsubclassWindow();
        PostMessageW(hwnd, WM_CLOSE, 0, 0);
    }
}

} // namespace

SYRINGE_HANDSHAKE(pInfo) {
    if (!pInfo) return E_POINTER;
    if (pInfo->cbSize < int(sizeof(*pInfo))) return E_INVALIDARG;
    if ((pInfo->exeCRC != kRetailCRC && pInfo->exeCRC != kLargeAddressAwareCRC) ||
        pInfo->exeFilesize != kExpectedExeSize ||
        pInfo->exeTimestamp != kExpectedExeTimestamp) {
        if (pInfo->Message && pInfo->cchMessage > 0) {
            std::snprintf(pInfo->Message, size_t(pInfo->cchMessage),
                          "RA2Use requires standard YR 1.001 gamemd.exe with Syringe.exe (retail or 4GB LAA)");
        }
        return E_FAIL;
    }
    if (pInfo->Message && pInfo->cchMessage > 0) {
        std::snprintf(pInfo->Message, size_t(pInfo->cchMessage), "RA2Use x86 / YR 1.001 single-player QA");
    }
    return S_OK;
}

DEFINE_HOOK(0x6875F3, RA2Use_ScenarioStart, 6) {
    (void)R;
    if (g_rt.activeQa()) {
        g_rt.skirmishLogged = false;
        g_rt.waitingLogged = false;
        restoreStartupFocus(Game::hWnd);
    }
    return 0;
}

DEFINE_HOOK(0x685659, RA2Use_ScenarioClear, 10) {
    (void)R;
    if (g_rt.activeQa()) {
        g_rt.closeRuns();
    }
    return 0;
}

DEFINE_HOOK(0x4F4583, RA2Use_Paint, 6) {
    (void)R;
    onPaint();
    return 0;
}

// WWMouseClass refresh can overwrite SetCoords from the desktop between a
// click and its queued release. Use the engine's own stored-XY branch.
DEFINE_HOOK(0x7BA0E9, RA2Use_MouseRefresh, 5) {
    (void)R;
    return g_rt.virtualInput ? 0x7BA0D9u : 0;
}

// These two game-local helpers poll physical keys for queue modifiers and
// WWKeyboardClass::Down respectively. KeyState alone feeds ToAscii, so even
// a mod using Down would otherwise see physical keys during a QA run.
DEFINE_HOOK_AGAIN(0x53EC70, RA2Use_KeyState, 5)
DEFINE_HOOK(0x53EC90, RA2Use_KeyState, 5) {
    if (!g_rt.virtualInput) return 0;
    R->EAX(g_rt.held[R->ECX() & 255] ? 0x8000u : 0u);
    return R->Origin() + 0x10u; // each helper's RET
}

// Keep simulation running in the background during an active QA run.
// In single-player skirmish, gamemd.exe spins in 500 ms Sleep loops while
// Game::IsFocused == 0 (inherited from exclusive-fullscreen DirectDraw surface
// loss). In windowed cnc-ddraw mode, surfaces are never lost; skipping the sleep
// loops keeps logic frames and paint advancing in the background.
DEFINE_HOOK(0x55D387, RA2Use_UnfocusedMainLoop, 6) {
    (void)R;
    return g_rt.activeQa() ? 0x55D3BBu : 0;
}

DEFINE_HOOK(0x5D2530, RA2Use_UnfocusedSurfaceRestore, 5) {
    (void)R;
    return g_rt.activeQa() ? 0x5D25C4u : 0;
}

DEFINE_HOOK(0x68FBD1, RA2Use_UnfocusedLoadStep1, 5) {
    (void)R;
    if (g_rt.activeQa()) {
        restoreStartupFocus(Game::hWnd);
        return 0x68FC2Bu;
    }
    return 0;
}

DEFINE_HOOK(0x690257, RA2Use_UnfocusedLoadStep2, 6) {
    (void)R;
    if (g_rt.activeQa()) {
        restoreStartupFocus(Game::hWnd);
        return 0x6902F4u;
    }
    return 0;
}

DEFINE_HOOK(0x6904C0, RA2Use_UnfocusedRestoreHelper, 5) {
    (void)R;
    return g_rt.activeQa() ? 0x69052Bu : 0;
}
