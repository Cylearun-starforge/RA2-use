// Windows reports the desktop and the client in the calling thread's DPI
// context. Do not change the renderer's DPI context during message delivery.
bool cursorBounds(HWND hwnd, RECT& clip, RECT& bounds) {
    const auto old = SetThreadDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
    if (!old) return false;
    bool ok = true;
    if (hwnd) {
        POINT origin{};
        ok = GetClientRect(hwnd, &bounds) && ClientToScreen(hwnd, &origin);
        if (ok) OffsetRect(&bounds, origin.x, origin.y);
    } else {
        bounds.left = GetSystemMetrics(SM_XVIRTUALSCREEN);
        bounds.top = GetSystemMetrics(SM_YVIRTUALSCREEN);
        bounds.right = bounds.left + GetSystemMetrics(SM_CXVIRTUALSCREEN);
        bounds.bottom = bounds.top + GetSystemMetrics(SM_CYVIRTUALSCREEN);
    }
    ok = ok && GetClipCursor(&clip);
    SetThreadDpiAwarenessContext(old);
    return ok;
}

// The windowed renderer can consume a virtual click and confine the desktop
// cursor to its client. Route virtual mouse messages once to the original
// YR 1.001 window procedure, which handles both tactical input and the UI
// queue. The Syringe handshake checks this engine version before activation.
void dispatchMouse(HWND hwnd, UINT msg, WPARAM buttons, LPARAM point) {
    RECT before{}, desktop{};
    const bool unrestricted = cursorBounds(nullptr, before, desktop) && EqualRect(&before, &desktop);
    const auto engine = reinterpret_cast<WNDPROC>(0x7775C0u);
    CallWindowProcA(engine, hwnd, msg, buttons, point);

    // Only undo a new, exact game-client clip during this synchronous call.
    // Preserve an existing restriction or any unrelated change on the desktop.
    if (!unrestricted || !g_rt.virtualInput || !isOwnedGameWindow(hwnd) || hwnd != Game::hWnd) return;
    RECT after{}, client{};
    if (!cursorBounds(hwnd, after, client) || EqualRect(&before, &after) || !EqualRect(&after, &client)) return;
    const bool released = ClipCursor(nullptr) != FALSE;
    char message[160]{};
    std::snprintf(message, sizeof message, "qa cursor-clip x=%ld y=%ld width=%ld height=%ld released=%d",
                  client.left, client.top, client.right - client.left, client.bottom - client.top, int(released));
    writeLogLine(message);
}

void syncPointer(int x, int y) {
    WWMouseClass::Instance->SetCoords(Point2D{x, y});
    auto* keyboard = WWKeyboardClass::Instance;
    keyboard->MouseQX = x;
    keyboard->MouseQY = y;
    keyboard->MousePos = Point2D{x, y};
}

// Only the Action executor can mark a call as virtual. No messages are sent
// to other windows, and neither the desktop cursor nor OS key state changes.
void __cdecl cbInput(void*, int event, int key, int x, int y) {
    HWND hwnd = g_rt.subclassedHwnd;
    if (!g_rt.virtualInput || !isSinglePlayer() || !isOwnedGameWindow(hwnd) ||
        hwnd != Game::hWnd || !g_rt.origWndProc) return;

    auto* keyboard = WWKeyboardClass::Instance;
    auto* mouse = WWMouseClass::Instance;
    const bool down = event == RU_INPUT_DOWN;
    if (key) {
        g_rt.held[key] = down ? 0x80 : 0;
        if (keyboard) keyboard->KeyState[key] = g_rt.held[key];
    }
    if (event == RU_INPUT_MOVE || key == VK_LBUTTON || key == VK_RBUTTON) {
        if (!mouse || !keyboard) return;
        syncPointer(x, y);
        WPARAM buttons = (g_rt.held[VK_SHIFT] ? MK_SHIFT : 0) |
                         (g_rt.held[VK_CONTROL] ? MK_CONTROL : 0);
        const LPARAM point = MAKELPARAM(x, y);
        if (event == RU_INPUT_MOVE || (key == VK_RBUTTON && down))
            dispatchMouse(hwnd, WM_MOUSEMOVE, buttons, point);
        if (event == RU_INPUT_MOVE || !g_rt.virtualInput) return;
        const bool left = key == VK_LBUTTON;
        if (down) buttons |= left ? MK_LBUTTON : MK_RBUTTON;
        const UINT msg = left ? (down ? WM_LBUTTONDOWN : WM_LBUTTONUP)
                              : (down ? WM_RBUTTONDOWN : WM_RBUTTONUP);
        dispatchMouse(hwnd, msg, buttons, point);
    } else {
        const UINT scan = MapVirtualKeyA(key, MAPVK_VK_TO_VSC);
        const LPARAM flags = 1u | (scan << 16) | (down ? 0u : 0xC0000000u);
        dispatch(hwnd, down ? WM_KEYDOWN : WM_KEYUP, key, flags, Origin::Executor);
    }
}
