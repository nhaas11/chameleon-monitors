// Chameleon Monitors' window: Kirigami and Kirigami Addons (FormCard).
// The rules and the actions come from the Python side (the "backend" object).
import QtQuick
import QtQuick.Controls as Controls
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import org.kde.kirigamiaddons.formcard as FormCard

Kirigami.ApplicationWindow {
    id: root

    required property var backend

    title: backend.appName
    width: Kirigami.Units.gridUnit * 38
    height: Kirigami.Units.gridUnit * 36
    minimumWidth: Kirigami.Units.gridUnit * 26
    minimumHeight: Kirigami.Units.gridUnit * 24

    // Rounder cards than Kirigami's default, the look of all Chameleon apps
    readonly property real cardRadius: Kirigami.Units.cornerRadius * 2.5

    pageStack.globalToolBar.style: Kirigami.ApplicationHeaderStyle.ToolBar
    pageStack.initialPage: page

    // Rules may have changed from the window menu while this window was in the background
    onActiveChanged: if (active) backend.reload()

    Connections {
        target: root.backend
        function onMessage(text, kind) {
            banner.text = text;
            banner.type = kind === "positive" ? Kirigami.MessageType.Positive
                        : kind === "error" ? Kirigami.MessageType.Error
                        : Kirigami.MessageType.Information;
            banner.visible = true;
        }
    }

    FormCard.FormCardPage {
        id: page

        title: root.backend.appName

        actions: [
            Kirigami.Action {
                text: qsTr("Add an Open App…")
                icon.name: "list-add"
                tooltip: qsTr("Choose from the apps that are open now, full-screen games too")
                onTriggered: addDialog.openAndAsk()
            },
            Kirigami.Action {
                text: qsTr("Window Rules")
                icon.name: "preferences-system-windows-actions"
                tooltip: qsTr("Open System Settings › Window Rules")
                onTriggered: root.backend.openWindowRules()
            }
        ]

        header: ColumnLayout {
            spacing: 0

            Kirigami.InlineMessage {
                Layout.fillWidth: true
                position: Kirigami.InlineMessage.Position.Header
                type: Kirigami.MessageType.Warning
                visible: !root.backend.scriptEnabled
                text: qsTr("The window menu entries are turned off (System Settings › KWin Scripts).")
                actions: Kirigami.Action {
                    text: qsTr("Turn On")
                    icon.name: "checkmark"
                    onTriggered: root.backend.turnOn()
                }
            }

            Kirigami.InlineMessage {
                id: banner
                Layout.fillWidth: true
                position: Kirigami.InlineMessage.Position.Header
                showCloseButton: true
                visible: false
            }
        }

        FormCard.FormCard {
            Layout.topMargin: Kirigami.Units.largeSpacing
            _cornerRadius: cardWidthRestricted ? root.cardRadius : 0

            FormCard.FormTextDelegate {
                icon.name: "window"
                text: qsTr("Right-click an app's title bar")
                description: qsTr("Open Extensions and pick Always Open on … The window moves there, and the app opens there from then on. Open on Any Monitor and Open on Any Desktop undo it. For full-screen games and other windows without a title bar, use Add an Open App.")
                textItem.wrapMode: Text.Wrap
            }
        }

        FormCard.FormHeader {
            title: qsTr("Remembered apps")
        }

        FormCard.FormCard {
            visible: root.backend.rules.length === 0
            _cornerRadius: cardWidthRestricted ? root.cardRadius : 0

            FormCard.FormPlaceholderMessageDelegate {
                icon.name: "monitor"
                text: qsTr("No apps yet")
                explanation: qsTr("Right-click a window's title bar to choose its monitor or desktop, or click Add an Open App.")
            }
        }

        Repeater {
            model: root.backend.rules

            delegate: FormCard.FormCard {
                id: ruleCard
                required property var modelData
                required property int index
                Layout.topMargin: index > 0 ? Kirigami.Units.largeSpacing : 0
                _cornerRadius: cardWidthRestricted ? root.cardRadius : 0

                FormCard.FormTextDelegate {
                    text: ruleCard.modelData.app
                    description: ruleCard.modelData.wmclass
                    textItem.font.weight: Font.DemiBold
                    trailing: Controls.Button {
                        icon.name: "edit-delete-remove"
                        text: qsTr("Remove")
                        display: Controls.AbstractButton.IconOnly
                        Controls.ToolTip.text: qsTr("Stop choosing where %1 opens").arg(ruleCard.modelData.app)
                        Controls.ToolTip.visible: hovered
                        Controls.ToolTip.delay: Kirigami.Units.toolTipDelay
                        onClicked: root.backend.remove(ruleCard.modelData.wmclass)
                    }
                }

                FormCard.FormDelegateSeparator {}

                FormCard.FormComboBoxDelegate {
                    text: qsTr("Monitor")
                    model: ruleCard.modelData.monitorOptions
                    textRole: "text"
                    valueRole: "value"
                    currentIndex: ruleCard.modelData.monitorIndex
                    displayMode: FormCard.FormComboBoxDelegate.ComboBox
                    onActivated: index => root.backend.setMonitor(ruleCard.modelData.wmclass,
                                                                  ruleCard.modelData.monitorOptions[index].value)
                }

                FormCard.FormDelegateSeparator {}

                FormCard.FormComboBoxDelegate {
                    text: qsTr("Desktop")
                    model: ruleCard.modelData.desktopOptions
                    textRole: "text"
                    valueRole: "value"
                    currentIndex: ruleCard.modelData.desktopIndex
                    displayMode: FormCard.FormComboBoxDelegate.ComboBox
                    onActivated: index => root.backend.setDesktop(ruleCard.modelData.wmclass,
                                                                  ruleCard.modelData.desktopOptions[index].value)
                }
            }
        }

        FormCard.FormSectionText {
            text: qsTr("These are ordinary KDE window rules: they also appear in System Settings › Window Rules, and keep working without this app.")
        }

        FormCard.FormSectionText {
            text: root.backend.appName + " " + root.backend.version + " · " + qsTr("part of Chameleon Tweaks")
        }
    }

    // Add an Open App: pick one of the open apps and where it should open
    Kirigami.Dialog {
        id: addDialog
        objectName: "addDialog"

        property var apps: []
        property string status: ""
        property int picked: -1

        function openAndAsk() {
            apps = [];
            picked = -1;
            status = qsTr("Asking KWin for the open windows…");
            monitorBox.currentIndex = 0;
            desktopBox.currentIndex = 0;
            open();
            root.backend.askForOpenApps();
        }

        title: qsTr("Add an Open App")
        preferredWidth: Kirigami.Units.gridUnit * 28
        preferredHeight: Kirigami.Units.gridUnit * 28
        padding: Kirigami.Units.largeSpacing
        standardButtons: Kirigami.Dialog.Cancel
        customFooterActions: [
            Kirigami.Action {
                text: qsTr("Save")
                icon.name: "document-save"
                enabled: addDialog.picked >= 0 && (monitorBox.currentIndex > 0 || desktopBox.currentIndex > 0)
                onTriggered: {
                    const app = addDialog.apps[addDialog.picked];
                    root.backend.addApp(app.wmclass, app.app, app.named,
                                        root.backend.monitorChoices[monitorBox.currentIndex].value,
                                        root.backend.desktopChoices[desktopBox.currentIndex].value);
                    addDialog.close();
                }
            }
        ]

        Connections {
            target: root.backend
            function onOpenApps(apps, reason) {
                addDialog.apps = apps;
                addDialog.status = reason !== "" ? reason : qsTr("Pick an app:");
            }
        }

        ColumnLayout {
            spacing: Kirigami.Units.largeSpacing

            Controls.Label {
                Layout.fillWidth: true
                text: addDialog.status
                wrapMode: Text.Wrap
            }

            Controls.ScrollView {
                Layout.fillWidth: true
                Layout.fillHeight: true
                Layout.preferredHeight: Kirigami.Units.gridUnit * 10

                ListView {
                    model: addDialog.apps
                    clip: true
                    delegate: Controls.ItemDelegate {
                        required property var modelData
                        required property int index
                        width: ListView.view.width
                        highlighted: index === addDialog.picked
                        text: modelData.app + (modelData.remembered ? qsTr("   (remembered)") : "")
                        Controls.ToolTip.text: modelData.wmclass
                        Controls.ToolTip.visible: hovered
                        Controls.ToolTip.delay: Kirigami.Units.toolTipDelay
                        onClicked: addDialog.picked = index
                    }
                }
            }

            GridLayout {
                columns: 2
                Layout.fillWidth: true

                Controls.Label { text: qsTr("Open on monitor:") }
                Controls.ComboBox {
                    id: monitorBox
                    Layout.fillWidth: true
                    model: root.backend.monitorChoices
                    textRole: "text"
                }
                Controls.Label { text: qsTr("Open on desktop:") }
                Controls.ComboBox {
                    id: desktopBox
                    Layout.fillWidth: true
                    model: root.backend.desktopChoices
                    textRole: "text"
                }
            }

            Controls.Label {
                Layout.fillWidth: true
                text: qsTr("The app's open windows move there now, and it opens there from then on.")
                wrapMode: Text.Wrap
                color: Kirigami.Theme.disabledTextColor
            }
        }
    }
}
