import QtQuick 2.9
import Lomiri.Components.Popups 1.3

// Loads the app, opens every page once and saves a screenshot of each.
// Run through tools/qml-smoke.sh; it fails on QML or python errors in the log.
Item {
    id: root
    width: 450
    height: 700

    property var app: loader.item
    property var py: null
    property var stack: null
    property string outDir: "/out"
    property var steps: []
    property int stepIndex: 0

    // Lomiri paints the background as the window color, which grabToImage
    // does not capture: draw it, or the screenshots are transparent
    Rectangle {
        anchors.fill: parent
        color: app ? app.backgroundColor : "white"
    }

    Loader {
        id: loader
        anchors.fill: parent
        source: "../../src/Main.qml"
    }

    function find(obj, test, depth) {
        if (!obj || depth > 8)
            return null;
        if (test(obj))
            return obj;
        var kids = obj.data || [];
        for (var i = 0; i < kids.length; i++) {
            var hit = find(kids[i], test, depth + 1);
            if (hit)
                return hit;
        }
        return null;
    }

    function listModel(items) {
        var model = Qt.createQmlObject("import QtQuick 2.9; ListModel {}", root);
        for (var i = 0; i < items.length; i++)
            model.append(items[i]);
        return model;
    }

    // grabToImage waits for the next frame; an unchanged scene renders none
    // until the next step changes the page, so force one.
    Rectangle {
        id: frameKick
        width: 1
        height: 1
        z: 1000
        color: "transparent"
    }

    function shot(name) {
        frameKick.color = frameKick.color == "#00000000" ? "#01000000" : "#00000000";
        (root.parent || root).grabToImage(function(result) {
            result.saveToFile(outDir + "/" + name + ".png");
        });
        console.log("SMOKE page " + name + " depth=" + stack.depth);
    }

    function expect(label, actual, expected) {
        if (actual === expected)
            console.log("SMOKE ok: " + label);
        else
            console.error("SMOKE MISMATCH " + label + ": got " + actual + ", want " + expected);
    }

    function downloadDialog() {
        return find(root, function(o) { return o.progress_visible !== undefined; }, 0);
    }

    function dialogButton(name) {
        return find(downloadDialog(), function(o) { return o.objectName === name; }, 0);
    }

    function download(url) {
        find(downloadDialog(), function(o) { return o.objectName === "downloadUrl"; }, 0).text = url;
        dialogButton("downloadButton").clicked();
    }

    // WCAG contrast ratio of two colors
    function contrast(a, b) {
        function lum(c) {
            function ch(v) { return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); }
            return 0.2126 * ch(c.r) + 0.7152 * ch(c.g) + 0.0722 * ch(c.b);
        }
        var l1 = lum(a), l2 = lum(b);
        return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
    }

    function next() {
        if (stepIndex >= steps.length) {
            console.log("SMOKE DONE");
            Qt.quit();
            return;
        }
        steps[stepIndex++]();
    }

    Timer {
        id: tick
        interval: 1200
        onTriggered: next()
    }

    function after(fn) {
        return function() { fn(); tick.start(); };
    }

    Component.onCompleted: {
        stack = find(app, function(o) { return o.push !== undefined && o.depth !== undefined; }, 0);
        py = find(app, function(o) { return o.importModule !== undefined; }, 0);
        steps = [
            after(function() {
                root.daysPage = stack.currentPage;
                expect("days at start", root.daysPage.dayModel.count, 2);
                expect("weekday label", app.dayLabel("2025-02-01").indexOf("Saturday") === 0, true);
                shot("01-days");
            }),
            function() {
                py.call("backend.find_tracks_by_day", ["2025-02-01"], function(tracks) {
                    app.path = ["2025-02-01"];
                    stack.push(Qt.resolvedUrl("../../src/ui/Track.qml"), {"model": listModel(tracks)});
                    tick.start();
                });
            },
            after(function() { shot("02-track"); }),
            function() {
                py.call("backend.find_events_by_day_track", ["2025-02-01", "Keynotes"], function(events) {
                    root.events = listModel(events);
                    stack.push(Qt.resolvedUrl("../../src/ui/Schedule.qml"), {"model": root.events});
                    tick.start();
                });
            },
            after(function() { shot("03-schedule"); }),
            after(function() {
                stack.push(Qt.resolvedUrl("../../src/ui/Lecture.qml"), {"model": root.events.get(0)});
            }),
            after(function() {
                var page = stack.currentPage;
                expect("lecture links", page.links.count, 5);
                expect("first link", page.links.get(0).kind, "event");
                var opened = "";
                app.openUrl = function(link) { opened = link; };
                page.abstractLabel.linkActivated("https://example.org/from-abstract");
                expect("link in abstract opened", opened, "https://example.org/from-abstract");
                shot("04-lecture");
            }),
            after(function() {
                root.lecturePage = stack.currentPage;
                expect("talk has no notes", root.lecturePage.notes.count, 0);
                root.lecturePage.addNote();
            }),
            after(function() {
                stack.currentPage.text = "Slide 12: the welcome numbers";
                shot("04b-note-edit");
            }),
            after(function() { stack.pop(); }),
            after(function() {
                expect("note on talk page", root.lecturePage.notes.count, 1);
                shot("04c-lecture-with-note");
            }),
            after(function() { root.lecturePage.addNote(); }),
            after(function() {
                expect("add note opens the talk's note", stack.currentPage.text, "Slide 12: the welcome numbers");
                stack.currentPage.text += "\nSlide 14: volunteers";
            }),
            after(function() { stack.pop(); }),
            after(function() {
                expect("still one note for the talk", root.lecturePage.notes.count, 1);
                expect("text appended", root.lecturePage.notes.get(0).text, "Slide 12: the welcome numbers\nSlide 14: volunteers");
            }),
            after(function() {
                stack.push(Qt.resolvedUrl("../../src/ui/Notes.qml"));
            }),
            after(function() {
                root.notesPage = stack.currentPage;
                expect("notes page count", root.notesPage.model.count, 1);
                expect("note linked to talk", root.notesPage.model.get(0).talk_title, "Welcome to FOSDEM 2025");
                var list = find(root.notesPage, function(o) { return o.section !== undefined && o.model === root.notesPage.model; }, 0);
                expect("notes grouped by day", list.section.property, "day");
                root.notesPage.newNote();
            }),
            after(function() {
                stack.currentPage.text = "Hallway: ask about the Lomiri port";
                stack.pop();
            }),
            after(function() {
                expect("free note added", root.notesPage.model.count, 2);
                expect("newest first", root.notesPage.model.get(0).text, "Hallway: ask about the Lomiri port");
                expect("free note has no talk", root.notesPage.model.get(0).talk_title, "");
                shot("06c-notes");
            }),
            after(function() { root.notesPage.openNote(1); }),
            after(function() {
                expect("editor shows note", stack.currentPage.text, "Slide 12: the welcome numbers\nSlide 14: volunteers");
                stack.currentPage.text = "Slide 12 and 13";
            }),
            after(function() { stack.pop(); }),
            after(function() {
                expect("note edited", root.notesPage.model.get(1).text, "Slide 12 and 13");
                root.notesPage.openNote(0);
            }),
            after(function() { stack.currentPage.deleteNote(); }),
            after(function() {
                expect("note deleted", root.notesPage.model.count, 1);
                expect("editor closed after delete", stack.currentPage, root.notesPage);
                stack.pop();
            }),
            after(function() { stack.push(Qt.resolvedUrl("../../src/ui/Now.qml")); }),
            after(function() { shot("05-now"); }),
            function() {
                py.call("backend.toggle", [root.events.get(0)], function(marked) {
                    expect("toggle marked", marked, true);
                    stack.push(Qt.resolvedUrl("../../src/ui/Checked.qml"));
                    tick.start();
                });
            },
            after(function() {
                expect("checked count", stack.currentPage.model.count, 1);
                shot("06-checked");
            }),
            function() {
                var item = stack.currentPage.model.get(0);
                stack.push(Qt.resolvedUrl("../../src/ui/Lecture.qml"), {"model": item});
                py.call("backend.toggle", [item], function(marked) {
                    expect("unmark from lecture page", marked, false);
                    stack.pop();
                    tick.start();
                });
            },
            function() {
                expect("checked count after unmark and back", stack.currentPage.model.count, 0);
                py.call("backend.toggle", [root.events.get(0)], function(marked) {
                    expect("mark again", marked, true);
                    tick.start();
                });
            },
            after(function() { stack.push(Qt.resolvedUrl("../../src/ui/Search.qml")); }),
            after(function() {
                find(stack.currentPage, function(o) { return o.objectName === "searchField"; }, 0).text = "pythonista";
            }),
            after(function() {
                expect("search results", stack.currentPage.model.count, 2);
                shot("06b-search");
            }),
            after(function() { stack.push(Qt.resolvedUrl("../../src/ui/About.qml")); }),
            after(function() { shot("07-about"); }),
            after(function() { stack.push(Qt.resolvedUrl("../../src/ui/Map.qml")); }),
            after(function() { shot("08-map"); }),
            after(function() {
                root.errorDialog = app.showError(
                    "Traceback (most recent call last):\n"
                    + "  File \"/repo/src/backend/__init__.py\", line 1, in fetch\n"
                    + "ValueError: unknown url type: 'htp://x'");
            }),
            after(function() {
                expect("error summary", root.errorDialog.summary, "ValueError: unknown url type: 'htp://x'");
                shot("08b-error");
            }),
            after(function() { root.errorDialog.showDetails = true; }),
            after(function() {
                shot("08c-error-details");
                PopupUtils.close(root.errorDialog);
            }),
            after(function() { app.load_schedule(false); }),
            after(function() {
                var field = find(downloadDialog(), function(o) { return o.objectName === "downloadUrl"; }, 0);
                expect("dialog suggests pretalx JSON", /^https:\/\/pretalx\.fosdem\.org\/fosdem-\d{4}\/p\/schedule\.json$/.test(field.text), true);
                download("file:///repo/tests/data/missing.xml");
            }),
            after(function() {
                expect("download failure message", downloadDialog() !== null && downloadDialog().error !== "", true);
                shot("09-download-error");
            }),
            after(function() {
                // double tap: the second press must not start a second download
                download("http://127.0.0.1:18765/small-update.xml");
                dialogButton("downloadButton").clicked();
            }),
            after(function() {}),
            after(function() {}),
            after(function() {}),
            after(function() {
                expect("dialog closed after download", downloadDialog(), null);
                shot("10-after-download");
            }),
            after(function() { stack.push(Qt.resolvedUrl("../../src/ui/Checked.qml")); }),
            after(function() {
                expect("checked count after download", stack.currentPage.model.count, 1);
                shot("11-checked-after-download");
            }),
            after(function() {
                // cancel while the download runs
                app.load_schedule(false);
                download("http://127.0.0.1:18765/one-day.xml");
                dialogButton("cancelButton").clicked();
            }),
            after(function() {}),
            after(function() {}),
            after(function() {
                expect("dialog closed after cancel", downloadDialog(), null);
                expect("days reloaded after cancelled dialog", root.daysPage.dayModel.count, 1);
                app.load_schedule(false);
                download("fake");
            }),
            after(function() {
                expect("days reloaded after download", root.daysPage.dayModel.count, 2);
                stack.push(Qt.resolvedUrl("../../src/ui/Now.qml"));
            }),
            after(function() {
                var page = stack.currentPage;
                root.nowPage = page;
                expect("now + next count (fake schedule)", page.model.count, 5);
                var list = find(page, function(o) { return o.section !== undefined && o.model === page.model; }, 0);
                expect("now page grouped", list.section.property, "group");
                expect("first talk hint", page.timeHint(page.model.get(0)), "ends in 30 min");
                expect("next talk hint", page.timeHint(page.model.get(2)), "starts in 15 min");
                expect("refresh timer runs while visible", page.refreshRunning, true);
                shot("12-now-fake");
            }),
            after(function() {
                var page = root.nowPage;
                // 1002 is a fake favorite: unmark it on its page
                var item = page.model.get(0);
                stack.push(Qt.resolvedUrl("../../src/ui/Lecture.qml"), {"model": item});
                py.call("backend.toggle", [item], function(marked) {
                    expect("unmark running talk", marked, false);
                });
            }),
            after(function() {
                expect("refresh timer stops when hidden", root.nowPage.refreshRunning, false);
                stack.pop();
            }),
            after(function() {
                expect("now star refreshed on return", root.nowPage.model.get(0).lecture_checked, false);
                py.call("backend.toggle", [root.nowPage.model.get(0)], function(marked) {
                    expect("mark running talk again", marked, true);
                });
            }),
            after(function() {
                // what the header's Home action does
                stack.clear();
                stack.push(Qt.resolvedUrl("../../src/ui/Days.qml"));
            }),
            after(function() {
                expect("home", stack.depth, 1);
                // Home replaced the Days page
                root.daysPage = stack.currentPage;
            }),
            after(function() {
                expect("accent readable (light)", contrast(app.accentTextColor, app.backgroundColor) >= 4.5, true);
                app.theme.name = "Lomiri.Components.Themes.SuruDark";
            }),
            after(function() {
                expect("accent readable (dark)", contrast(app.accentTextColor, app.backgroundColor) >= 4.5, true);
                app.theme.name = "Lomiri.Components.Themes.Ambiance";
            }),
            // the fake schedule marks favorites itself
            after(function() { stack.push(Qt.resolvedUrl("../../src/ui/Checked.qml")); }),
            after(function() {
                var page = stack.currentPage;
                var clash = "";
                for (var i = 0; i < page.model.count; i++) {
                    if (page.model.get(i).id === 1002)
                        clash = page.model.get(i).clash_titles;
                }
                expect("agenda clash", clash, "Python Performance Optimization");
                expect("agenda favorites", page.model.count, 7);
                var list = find(page, function(o) { return o.section !== undefined && o.model === page.model; }, 0);
                expect("agenda grouped by day", list.section.property, "day");
                shot("13-agenda");
            }),
            after(function() {
                app.load_schedule(false);
                download("http://127.0.0.1:18765/fosdem2027-sample.json");
            }),
            after(function() {}),
            after(function() {}),
            after(function() {
                expect("dialog closed after JSON download", downloadDialog(), null);
                expect("days from JSON", root.daysPage.dayModel.count, 1);
                expect("JSON day", root.daysPage.dayModel.get(0).date, "2027-01-30");
            }),
        ];
        tick.interval = 2500;
        tick.start();
        tick.interval = 1200;
    }

    property var events: null
    property var errorDialog: null
    property var daysPage: null
    property var nowPage: null
    property var lecturePage: null
    property var notesPage: null
}
