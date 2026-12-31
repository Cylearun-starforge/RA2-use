// Included by ra2use_host.cpp. Recheck live game state immediately before
// issuing each order. The player may see a cell well outside the current view.
int visibleCell(int x, int y, CellClass*& cell) {
    if (x < 0 || x > RU_MAX_CELL || y < 0 || y > RU_MAX_CELL) return RU_ORDER_REFUSED;
    const CellStruct pos{short(x), short(y)};
    if (!MapClass::Instance.IsWithinUsableArea(pos, true)) return RU_ORDER_REFUSED;
    cell = MapClass::Instance.TryGetCellAt(pos);
    if (!cell) return RU_ORDER_REFUSED;
    if (cell->IsShrouded() || cell->IsFogged()) return RU_ORDER_NOT_VISIBLE;
    return RU_ORDER_ACCEPTED;
}

int __cdecl cbCamera(void*, int id, int x, int y) {
    if (!isSinglePlayer() || !TacticalClass::Instance) return RU_ORDER_REFUSED;
    if (id) {
        TechnoClass* obj = findLiveTechnoById(id);
        if (!obj || obj->Owner != HouseClass::CurrentPlayer) return RU_ORDER_NOT_OWNED;
        const CellStruct pos = obj->GetMapCoords();
        x = pos.X;
        y = pos.Y;
    }
    CellClass* cell = nullptr;
    const int status = visibleCell(x, y, cell);
    if (status != RU_ORDER_ACCEPTED) return status;
    CoordStruct world = cell->GetCoordsWithBridge();
    TacticalClass::Instance->SetTacticalPosition(&world);
    return RU_ORDER_ACCEPTED;
}

int __cdecl cbCombat(void*, int kind, int x, int y) {
    if (!isSinglePlayer()) return RU_ORDER_REFUSED;
    std::vector<TechnoClass*> selection;
    int err = RU_ORDER_REFUSED;
    if (!gatherOwnedSelection(HouseClass::CurrentPlayer, selection, err)) return err;
    CellClass* cell = nullptr;
    if (kind == RU_KIND_ATTACK_MOVE) {
        const int status = visibleCell(x, y, cell);
        if (status != RU_ORDER_ACCEPTED) return status;
    }

    bool issued = false;
    for (TechnoClass* obj : selection) {
        if (!obj->IsControllable()) continue;
        switch (kind) {
        case RU_KIND_STOP:
            issued |= obj->ClickedEvent(EventType::Idle);
            break;
        case RU_KIND_GUARD:
            issued |= obj->ClickedMission(Mission::Area_Guard, nullptr, nullptr, nullptr);
            break;
        case RU_KIND_SCATTER:
            if (obj->CanScatter()) issued |= obj->ClickedEvent(EventType::Scatter);
            break;
        case RU_KIND_ATTACK_MOVE: {
            const auto* type = obj->GetTechnoType();
            CellStruct dest{short(x), short(y)};
            if (type && type->CanAttackMove() && obj->MouseOverCell(&dest, false, false) == Action::Move)
                issued |= obj->CellClickedAction(Action::AttackMoveNav, &dest, &dest, false);
            break;
        }
        }
    }
    return issued ? RU_ORDER_ACCEPTED : RU_ORDER_REFUSED;
}

int __cdecl cbGroup(void*, int kind, int number) {
    if (!isSinglePlayer() || number < 0 || number > 9) return RU_ORDER_REFUSED;
    HouseClass* player = HouseClass::CurrentPlayer;
    std::vector<TechnoClass*> members;
    if (kind == RU_KIND_GROUP_SET) {
        int err = RU_ORDER_REFUSED;
        if (!gatherOwnedSelection(player, members, err)) return err;
        for (TechnoClass* obj : members)
            if (!obj->IsControllable()) return RU_ORDER_REFUSED;
        // Use the engine's control groups so normal hotkeys see the same bindings.
        for (TechnoClass* obj : TechnoClass::Array)
            if (obj && obj->Owner == player && obj->Group == number) obj->Group = -1;
        for (TechnoClass* obj : members) obj->Group = number;
        return RU_ORDER_ACCEPTED;
    }
    if (kind != RU_KIND_GROUP_SELECT) return RU_ORDER_REFUSED;
    for (TechnoClass* obj : TechnoClass::Array) {
        if (!isLiveOnMap(obj) || obj->Owner != player || obj->Group != number) continue;
        if (obj->IsSelected || obj->CanBeSelectedNow()) members.push_back(obj);
    }
    if (members.empty()) return RU_ORDER_REFUSED;
    MapClass::UnselectAll();
    for (TechnoClass* obj : members) {
        obj->Select();
        if (!obj->IsSelected) return RU_ORDER_REFUSED;
    }
    return RU_ORDER_ACCEPTED;
}

int __cdecl cbBuilding(void*, int kind, int id) {
    if (!isSinglePlayer()) return RU_ORDER_REFUSED;
    TechnoClass* obj = findLiveTechnoById(id);
    if (!obj || obj->Owner != HouseClass::CurrentPlayer) return RU_ORDER_NOT_OWNED;
    // IsControllable is false for passive buildings such as a power plant.
    // The corresponding sidebar tool decides whether the player can act.
    if (obj->WhatAmI() != AbstractType::Building) return RU_ORDER_REFUSED;
    auto* b = static_cast<BuildingClass*>(obj);
    if (!b->Type || b->CurrentMission == Mission::Construction || b->CurrentMission == Mission::Selling ||
        b->QueuedMission == Mission::Selling) return RU_ORDER_REFUSED;

    EventType event;
    switch (kind) {
    case RU_KIND_SELL:
        if (b->Type->Unsellable || !b->CanBeSold()) return RU_ORDER_REFUSED;
        event = EventType::Sell;
        break;
    case RU_KIND_REPAIR:
        if (!b->IsBeingRepaired && (!b->CanBeRepaired() || b->Health >= b->Type->Strength))
            return RU_ORDER_REFUSED;
        event = EventType::Repair;
        break;
    case RU_KIND_TOGGLE_POWER:
        if (!b->Type->CanTogglePower()) return RU_ORDER_REFUSED;
        event = b->HasPower ? EventType::PowerOff : EventType::PowerOn;
        break;
    case RU_KIND_PRIMARY:
        if (!b->IsControllable() || b->Type->Factory == AbstractType::None) return RU_ORDER_REFUSED;
        // Primary is a toggle event. Never clear the requested primary.
        if (b->IsPrimaryFactory) return RU_ORDER_ACCEPTED;
        event = EventType::Primary;
        break;
    default:
        return RU_ORDER_REFUSED;
    }
    return b->ClickedEvent(event) ? RU_ORDER_ACCEPTED : RU_ORDER_REFUSED;
}

int __cdecl cbProduction(void*, int kind, const char* type) {
    if (!isSinglePlayer()) return RU_ORDER_REFUSED;
    HouseClass* player = HouseClass::CurrentPlayer;
    BuildableEntry entry{};
    if (!findSidebarCameo(player, type, &entry) || !entry.technoType) return RU_ORDER_REFUSED;
    const auto* product = entry.technoType;
    EventType event;
    if (kind == RU_KIND_SUSPEND) {
        // CountTotal includes waiting items. Pausing by category alone could
        // stop an unrelated item at the front of that factory's queue.
        const auto* factory = player->GetFactoryProducing(product);
        if (!factory || factory->Owner != player || !factory->Object || factory->Object->GetType() != product ||
            factory->IsDone() || factory->IsSuspended) return RU_ORDER_REFUSED;
        event = EventType::Suspend;
    } else if (kind == RU_KIND_ABANDON && (entry.buildState == RU_BUILD_PRODUCING ||
                                          entry.buildState == RU_BUILD_READY)) {
        event = EventType::Abandon;
    } else return RU_ORDER_REFUSED;

    EventClass order(player->ArrayIndex, event, static_cast<int>(entry.itemType),
                     entry.itemIndex, product->Naval ? TRUE : FALSE);
    return EventClass::OutList.Add(order) ? RU_ORDER_ACCEPTED : RU_ORDER_REFUSED;
}

int __cdecl cbFireSuperweapon(void*, const char* type, int x, int y) {
    if (!isSinglePlayer() || !type || !type[0]) return RU_ORDER_REFUSED;
    HouseClass* player = HouseClass::CurrentPlayer;
    for (int i = 0; i < player->Supers.Count; ++i) {
        SuperClass* sw = player->Supers.Items[i];
        if (!sw || sw->Owner != player || !sw->IsPresent || !sw->Type || _stricmp(sw->Type->ID, type)) continue;
        if (!sw->IsReady || sw->IsSuspended || !sw->CanFire()) return RU_ORDER_NOT_READY;
        CellClass* cell = nullptr;
        const int status = visibleCell(x, y, cell);
        if (status != RU_ORDER_ACCEPTED) return status;
        // Leave targeting effects, cost and recharge to the player's ordinary order.
        const CellStruct target{short(x), short(y)};
        EventClass order(player->ArrayIndex, EventType::SpecialPlace, i, target);
        return EventClass::OutList.Add(order) ? RU_ORDER_ACCEPTED : RU_ORDER_REFUSED;
    }
    return RU_ORDER_NOT_OWNED;
}
