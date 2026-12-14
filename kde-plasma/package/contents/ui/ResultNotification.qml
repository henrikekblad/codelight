// SPDX-FileCopyrightText: 2026 Henrik Ekblad
// SPDX-License-Identifier: MIT
//
// Desktop notification for the outcome of an account action. Loaded through a
// Loader so a missing module costs the notification, not the applet.

import org.kde.notification

Notification {
    componentName: "plasma_workspace"
    eventId: "notification"
    title: "codelight"
    iconName: "codelight"
    autoDelete: false
}
