using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Threading;
using System.Windows.Automation;
using System.Windows.Forms;

namespace EtaMcp
{
    public static class EtaUiService
    {
        [DllImport("user32.dll")]
        private static extern bool SetForegroundWindow(IntPtr hWnd);

        [DllImport("user32.dll")]
        private static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);

        [DllImport("user32.dll")]
        private static extern bool IsIconic(IntPtr hWnd);

        private const int SW_RESTORE = 9;

        private static Process ResolveProcess(int pid)
        {
            if (pid > 0)
            {
                return Process.GetProcessById(pid);
            }
            Process[] procs = Process.GetProcessesByName("DuToanEta");
            if (procs.Length == 0)
            {
                procs = Process.GetProcessesByName("ThamTraEta");
            }
            if (procs.Length == 0)
            {
                throw new InvalidOperationException("No running DuToanEta or ThamTraEta process found. Call eta_app_launch first.");
            }
            for (int i = 0; i < procs.Length; i++)
            {
                if (procs[i].MainWindowHandle != IntPtr.Zero) return procs[i];
            }
            return procs[0];
        }

        private static void FocusHandle(IntPtr hwnd)
        {
            if (hwnd == IntPtr.Zero) return;
            if (IsIconic(hwnd))
            {
                ShowWindow(hwnd, SW_RESTORE);
            }
            SetForegroundWindow(hwnd);
            Thread.Sleep(150);
        }

        public static Dictionary<string, object> AppLaunch(string etaFilePath, int waitSeconds)
        {
            if (waitSeconds <= 0) waitSeconds = 10;
            if (waitSeconds > 60) waitSeconds = 60;

            string exePath = Path.Combine(EtaDbService.GetEtaExeDir(), "DuToanEta.exe");
            if (!File.Exists(exePath))
            {
                throw new FileNotFoundException("DuToanEta.exe not found: " + exePath);
            }

            ProcessStartInfo psi = new ProcessStartInfo();
            psi.FileName = exePath;
            psi.WorkingDirectory = EtaDbService.GetEtaExeDir();
            if (!string.IsNullOrEmpty(etaFilePath))
            {
                psi.Arguments = "\"" + etaFilePath + "\"";
            }

            Process p = Process.Start(psi);
            if (p == null) throw new InvalidOperationException("Failed to start DuToanEta.exe");

            DateTime deadline = DateTime.UtcNow.AddSeconds(waitSeconds);
            while (DateTime.UtcNow < deadline)
            {
                p.Refresh();
                if (p.HasExited) break;
                if (p.MainWindowHandle != IntPtr.Zero && !string.IsNullOrEmpty(p.MainWindowTitle))
                {
                    break;
                }
                Thread.Sleep(300);
            }

            Dictionary<string, object> res = new Dictionary<string, object>();
            res["pid"] = p.Id;
            res["has_exited"] = p.HasExited;
            res["window_title"] = p.HasExited ? "" : p.MainWindowTitle;
            res["window_handle"] = p.HasExited ? 0 : p.MainWindowHandle.ToInt64();
            res["eta_file"] = etaFilePath;
            return res;
        }

        public static Dictionary<string, object> AppStatus()
        {
            string[] names = new string[] { "DuToanEta", "ThamTraEta" };
            List<Dictionary<string, object>> list = new List<Dictionary<string, object>>();

            for (int n = 0; n < names.Length; n++)
            {
                Process[] procs = Process.GetProcessesByName(names[n]);
                for (int i = 0; i < procs.Length; i++)
                {
                    Process p = procs[i];
                    Dictionary<string, object> item = new Dictionary<string, object>();
                    item["process_name"] = p.ProcessName;
                    item["pid"] = p.Id;
                    item["responding"] = p.Responding;
                    item["window_title"] = p.MainWindowTitle;
                    item["window_handle"] = p.MainWindowHandle.ToInt64();

                    if (p.MainWindowHandle != IntPtr.Zero)
                    {
                        try
                        {
                            AutomationElement root = AutomationElement.FromHandle(p.MainWindowHandle);
                            AutomationElementCollection children = root.FindAll(TreeScope.Children, Condition.TrueCondition);
                            item["top_child_count"] = children.Count;
                        }
                        catch { }
                    }
                    list.Add(item);
                }
            }

            Dictionary<string, object> res = new Dictionary<string, object>();
            res["running_count"] = list.Count;
            res["processes"] = list;
            return res;
        }

        private class UiNode
        {
            public AutomationElement Element;
            public int Depth;
        }

        private static List<string> GetSupportedPatternNames(AutomationElement el)
        {
            List<string> names = new List<string>();
            try
            {
                AutomationPattern[] patterns = el.GetSupportedPatterns();
                for (int i = 0; i < patterns.Length; i++)
                {
                    string pn = patterns[i].ProgrammaticName;
                    if (pn.EndsWith("PatternIdentifiers.Pattern"))
                    {
                        pn = pn.Replace("PatternIdentifiers.Pattern", "");
                    }
                    names.Add(pn);
                }
            }
            catch { }
            return names;
        }

        public static Dictionary<string, object> UiInspect(
            int pid,
            string nameContains,
            string controlType,
            int maxDepth,
            int maxNodes)
        {
            if (maxDepth <= 0) maxDepth = 4;
            if (maxDepth > 8) maxDepth = 8;
            if (maxNodes <= 0) maxNodes = 150;
            if (maxNodes > 400) maxNodes = 400;

            Process p = ResolveProcess(pid);
            if (p.MainWindowHandle == IntPtr.Zero)
            {
                throw new InvalidOperationException("Process has no main window handle.");
            }

            AutomationElement root = AutomationElement.FromHandle(p.MainWindowHandle);
            Queue<UiNode> q = new Queue<UiNode>();
            q.Enqueue(new UiNode { Element = root, Depth = 0 });

            List<Dictionary<string, object>> nodes = new List<Dictionary<string, object>>();
            int visited = 0;

            while (q.Count > 0 && nodes.Count < maxNodes && visited < 2000)
            {
                UiNode cur = q.Dequeue();
                visited++;

                AutomationElement el = cur.Element;
                string name = "";
                string autoId = "";
                string ctName = "";
                string clsName = "";
                bool enabled = false;

                try
                {
                    name = el.Current.Name ?? "";
                    autoId = el.Current.AutomationId ?? "";
                    ctName = el.Current.ControlType != null ? el.Current.ControlType.ProgrammaticName : "";
                    if (ctName.StartsWith("ControlType.")) ctName = ctName.Substring("ControlType.".Length);
                    clsName = el.Current.ClassName ?? "";
                    enabled = el.Current.IsEnabled;
                }
                catch { continue; }

                bool matchName = string.IsNullOrEmpty(nameContains) ||
                                 name.IndexOf(nameContains, StringComparison.OrdinalIgnoreCase) >= 0 ||
                                 autoId.IndexOf(nameContains, StringComparison.OrdinalIgnoreCase) >= 0;
                bool matchType = string.IsNullOrEmpty(controlType) ||
                                 ctName.IndexOf(controlType, StringComparison.OrdinalIgnoreCase) >= 0;

                if (matchName && matchType)
                {
                    Dictionary<string, object> nObj = new Dictionary<string, object>();
                    nObj["depth"] = cur.Depth;
                    nObj["name"] = name;
                    nObj["automation_id"] = autoId;
                    nObj["control_type"] = ctName;
                    nObj["class_name"] = clsName;
                    nObj["is_enabled"] = enabled;
                    nObj["patterns"] = GetSupportedPatternNames(el);
                    nodes.Add(nObj);
                }

                if (cur.Depth < maxDepth)
                {
                    try
                    {
                        AutomationElement child = TreeWalker.ControlViewWalker.GetFirstChild(el);
                        while (child != null)
                        {
                            q.Enqueue(new UiNode { Element = child, Depth = cur.Depth + 1 });
                            child = TreeWalker.ControlViewWalker.GetNextSibling(child);
                        }
                    }
                    catch { }
                }
            }

            Dictionary<string, object> res = new Dictionary<string, object>();
            res["pid"] = p.Id;
            res["window_title"] = p.MainWindowTitle;
            res["returned_nodes"] = nodes.Count;
            res["nodes"] = nodes;
            return res;
        }

        private static AutomationElement FindElement(AutomationElement root, string targetName, string targetAutomationId)
        {
            Queue<UiNode> q = new Queue<UiNode>();
            q.Enqueue(new UiNode { Element = root, Depth = 0 });
            int visited = 0;

            while (q.Count > 0 && visited < 2500)
            {
                UiNode cur = q.Dequeue();
                visited++;
                AutomationElement el = cur.Element;
                try
                {
                    string name = el.Current.Name ?? "";
                    string autoId = el.Current.AutomationId ?? "";

                    if (!string.IsNullOrEmpty(targetAutomationId) &&
                        string.Equals(autoId, targetAutomationId, StringComparison.OrdinalIgnoreCase))
                    {
                        return el;
                    }
                    if (!string.IsNullOrEmpty(targetName) &&
                        name.IndexOf(targetName, StringComparison.OrdinalIgnoreCase) >= 0)
                    {
                        return el;
                    }

                    if (cur.Depth < 7)
                    {
                        AutomationElement child = TreeWalker.ControlViewWalker.GetFirstChild(el);
                        while (child != null)
                        {
                            q.Enqueue(new UiNode { Element = child, Depth = cur.Depth + 1 });
                            child = TreeWalker.ControlViewWalker.GetNextSibling(child);
                        }
                    }
                }
                catch { }
            }
            return null;
        }

        private static bool TryActivateElement(AutomationElement el)
        {
            object pat;
            if (el.TryGetCurrentPattern(InvokePattern.Pattern, out pat))
            {
                ((InvokePattern)pat).Invoke();
                return true;
            }
            if (el.TryGetCurrentPattern(SelectionItemPattern.Pattern, out pat))
            {
                ((SelectionItemPattern)pat).Select();
                return true;
            }
            if (el.TryGetCurrentPattern(TogglePattern.Pattern, out pat))
            {
                ((TogglePattern)pat).Toggle();
                return true;
            }
            if (el.TryGetCurrentPattern(ExpandCollapsePattern.Pattern, out pat))
            {
                ((ExpandCollapsePattern)pat).Expand();
                return true;
            }
            return false;
        }

        public static Dictionary<string, object> UiAction(
            int pid,
            string action,
            string targetName,
            string targetAutomationId,
            string text,
            string keys)
        {
            if (string.IsNullOrEmpty(action)) throw new ArgumentException("action is required");

            Process p = ResolveProcess(pid);
            if (p.MainWindowHandle == IntPtr.Zero)
            {
                throw new InvalidOperationException("Process has no main window handle.");
            }

            FocusHandle(p.MainWindowHandle);
            string act = action.Trim().ToLowerInvariant();
            Dictionary<string, object> res = new Dictionary<string, object>();
            res["pid"] = p.Id;
            res["action"] = act;

            if (act == "focus")
            {
                res["ok"] = true;
                return res;
            }

            if (act == "send_keys")
            {
                if (string.IsNullOrEmpty(keys)) throw new ArgumentException("keys is required for send_keys");
                SendKeys.SendWait(keys);
                res["ok"] = true;
                res["keys"] = keys;
                return res;
            }

            AutomationElement root = AutomationElement.FromHandle(p.MainWindowHandle);
            AutomationElement target = FindElement(root, targetName, targetAutomationId);
            if (target == null)
            {
                throw new InvalidOperationException(string.Format(
                    "UI element not found (name='{0}', automation_id='{1}')", targetName, targetAutomationId));
            }

            if (act == "click" || act == "invoke")
            {
                bool invoked = TryActivateElement(target);
                if (!invoked)
                {
                    target.SetFocus();
                    SendKeys.SendWait("{ENTER}");
                }
                res["ok"] = true;
                res["target_name"] = target.Current.Name;
                return res;
            }

            if (act == "set_value")
            {
                object pat;
                if (target.TryGetCurrentPattern(ValuePattern.Pattern, out pat))
                {
                    ((ValuePattern)pat).SetValue(text ?? "");
                }
                else
                {
                    target.SetFocus();
                    SendKeys.SendWait("^a");
                    SendKeys.SendWait(text ?? "");
                }
                res["ok"] = true;
                res["target_name"] = target.Current.Name;
                return res;
            }

            throw new ArgumentException("Unsupported action: " + action + ". Use focus, click, invoke, set_value, or send_keys.");
        }

        public static Dictionary<string, object> UiTriggerExportExcel(int pid, string outputXlsxPath, int waitSeconds)
        {
            if (waitSeconds <= 0) waitSeconds = 5;
            Process p = ResolveProcess(pid);
            if (p.MainWindowHandle == IntPtr.Zero)
            {
                throw new InvalidOperationException("Process has no main window handle.");
            }

            FocusHandle(p.MainWindowHandle);
            AutomationElement root = AutomationElement.FromHandle(p.MainWindowHandle);

            AutomationElement btn = FindElement(root, "Xuất Excel", null);
            if (btn == null) btn = FindElement(root, "Excel", null);
            if (btn == null)
            {
                Dictionary<string, object> fail = new Dictionary<string, object>();
                fail["ok"] = false;
                fail["message"] = "Could not locate 'Xuất Excel' or 'Excel' control automatically. Use eta_ui_inspect to find the exact button name.";
                return fail;
            }

            bool clicked = TryActivateElement(btn);
            if (!clicked)
            {
                btn.SetFocus();
                SendKeys.SendWait("{ENTER}");
            }

            Thread.Sleep(1000);
            bool dialogHandled = false;
            if (!string.IsNullOrEmpty(outputXlsxPath))
            {
                DateTime deadline = DateTime.UtcNow.AddSeconds(waitSeconds);
                while (DateTime.UtcNow < deadline)
                {
                    AutomationElement dialog = FindElement(root, "Save", null);
                    if (dialog == null) dialog = FindElement(root, "Lưu", null);
                    if (dialog != null)
                    {
                        AutomationElement edit = FindElement(dialog, "File name", "1001");
                        if (edit != null)
                        {
                            object vpat;
                            if (edit.TryGetCurrentPattern(ValuePattern.Pattern, out vpat))
                            {
                                ((ValuePattern)vpat).SetValue(outputXlsxPath);
                                SendKeys.SendWait("{ENTER}");
                                dialogHandled = true;
                                break;
                            }
                        }
                    }
                    Thread.Sleep(400);
                }
            }

            Dictionary<string, object> res = new Dictionary<string, object>();
            res["ok"] = true;
            res["clicked_control"] = btn.Current.Name;
            res["save_dialog_handled"] = dialogHandled;
            res["output_xlsx_path"] = outputXlsxPath;
            return res;
        }
    }
}
