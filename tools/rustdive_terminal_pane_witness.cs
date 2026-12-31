// Independent read-only UI Automation witness for the hosted Terminal probe.
// Receipts contain only bounded counters and flags, never observed text.
using System;
using System.Collections.Generic;
using System.Globalization;
using System.Text.RegularExpressions;
using System.Windows.Automation;

static class TerminalPaneWitness
{
    static readonly HashSet<string> SeenStages = new HashSet<string>();

    static void Mark(string stage)
    {
        if (!SeenStages.Add(stage)) return;
        Console.WriteLine("RD-STAGE:" + stage);
        Console.Out.Flush();
    }

    static string Bool(bool value) { return value ? "true" : "false"; }

    [MTAThread]
    static int Main(string[] args)
    {
        long hwnd;
        int pid;
        if (args.Length != 4 || !long.TryParse(args[0], out hwnd) || hwnd == 0 ||
            !int.TryParse(args[1], out pid) || pid <= 0 || args[2] == args[3]) return 2;
        Mark("witness-started");
        bool owner = false, complete = false, focusedSame = false, runtimeId = false, negative = false;
        int matches = 0, focused = 0;
        try
        {
            AutomationElement root = AutomationElement.FromHandle(new IntPtr(hwnd));
            if (root == null || root.Current.ProcessId != pid || root.Current.NativeWindowHandle != hwnd)
                throw new InvalidOperationException();
            owner = true;
            Mark("root-bound");
            TreeWalker walker = TreeWalker.RawViewWalker;
            Queue<AutomationElement> pending = new Queue<AutomationElement>();
            pending.Enqueue(root);
            int visited = 0;
            while (pending.Count != 0 && visited < 96)
            {
                AutomationElement el = pending.Dequeue();
                visited++;
                if (el.Current.ProcessId != pid) continue;
                Mark("tree-walk");
                AutomationElement child = walker.GetFirstChild(el);
                for (; child != null && visited + pending.Count < 96; child = walker.GetNextSibling(child))
                    pending.Enqueue(child);
                if (child != null) throw new InvalidOperationException();
                if (el.Current.IsOffscreen || el.Current.IsPassword) continue;
                object pattern;
                if (!el.TryGetCurrentPattern(TextPattern.Pattern, out pattern)) continue;
                Mark("text-pattern-bound");
                var ranges = ((TextPattern)pattern).GetVisibleRanges();
                Mark("visible-ranges-read");
                if (ranges.Length > 32) throw new InvalidOperationException();
                bool positive = false;
                foreach (var range in ranges)
                {
                    string text = range.GetText(4097);
                    if (text == null || text.Length > 4096) throw new InvalidOperationException();
                    foreach (string line in Regex.Split(text, "\\r\\n|\\r|\\n"))
                    {
                        string literal = line.TrimEnd(' ');
                        positive |= string.Equals(literal, args[2], StringComparison.Ordinal);
                        negative |= string.Equals(literal, args[3], StringComparison.Ordinal);
                    }
                }
                if (!positive) continue;
                matches++;
                if (!el.Current.HasKeyboardFocus || !el.Current.IsEnabled) continue;
                focused++;
                int[] id = el.GetRuntimeId();
                runtimeId = id != null && id.Length != 0;
                AutomationElement current = AutomationElement.FocusedElement;
                focusedSame = current != null && current.Equals(el);
                Mark("focused-element-read");
            }
            complete = pending.Count == 0;
        }
        catch (Exception)
        {
            // Omit COM provider errors: they may include UI content.
            complete = false;
        }
        Mark("witness-finished");
        Console.WriteLine("{\"owner_matches\":" + Bool(owner) + ",\"matches\":" + matches.ToString(CultureInfo.InvariantCulture) +
            ",\"focused_matches\":" + focused.ToString(CultureInfo.InvariantCulture) + ",\"runtime_id_present\":" + Bool(runtimeId) +
            ",\"exact_text_matches\":" + Bool(matches == 1 && !negative) + ",\"exact_pane_input_surface\":" + Bool(focusedSame) +
            ",\"complete\":" + Bool(complete) + "}");
        return 0;
    }
}
