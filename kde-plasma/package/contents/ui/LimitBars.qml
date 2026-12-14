// SPDX-FileCopyrightText: 2026 Henrik Ekblad
// SPDX-License-Identifier: MIT
//
// The usage meters of one agent or account.

pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Layouts

import org.kde.kirigami as Kirigami

ColumnLayout {
    id: bars

    required property var plasmoidItem
    // Anything with a `limits` list: an agent's usage or a saved account.
    required property var usage

    // The key is omitted (not []) when there is no window.
    // Capped at two, matching the GNOME client.
    readonly property var limits: bars.usage && Array.isArray(bars.usage.limits) ? bars.usage.limits.slice(0, 2) : []

    spacing: Kirigami.Units.smallSpacing
    visible: bars.limits.length > 0

    Repeater {
        // A count, not the list itself, so values update in place.
        model: bars.limits.length
        delegate: UsageBar {
            id: meter
            required property int index
            readonly property var limit: bars.limits[meter.index] || null

            Layout.fillWidth: true
            colorMode: bars.plasmoidItem.effectiveColorMode
            textColor: bars.plasmoidItem.paletteText
            disabledTextColor: bars.plasmoidItem.paletteDisabled
            label: meter.limit && meter.limit.label ? String(meter.limit.label) : ""
            pct: meter.limit && typeof meter.limit.pct === "number" ? meter.limit.pct : 0.0
            reset: meter.limit && meter.limit.reset ? String(meter.limit.reset) : ""
        }
    }
}
