using System;
using System.Collections;
using System.Collections.Generic;
using System.Data;
using System.Globalization;
using System.IO;
using System.Reflection;
using ETADat;
using EtaIOKC;
using Newtonsoft.Json.Linq;

namespace EtaMcp
{
    public static class EtaEtaxService
    {
        private const string Sep = "\u2013\u00B9";
        private static Assembly _etaExeAsm = null;

        public static bool IsEtaxPath(string path)
        {
            return !string.IsNullOrEmpty(path) && path.EndsWith(".etax", StringComparison.OrdinalIgnoreCase);
        }

        private static void EnsureEtaExeLoaded()
        {
            if (_etaExeAsm == null)
            {
                string exePath = Path.Combine(EtaDbService.GetEtaExeDir(), "DuToanEta.exe");
                _etaExeAsm = Assembly.LoadFrom(exePath);
            }
        }

        private static object GetFieldVal(object target, string fieldName)
        {
            if (target == null) return null;
            FieldInfo fi = target.GetType().GetField(fieldName, BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance);
            if (fi == null) return null;
            return fi.GetValue(target);
        }

        private static void SetFieldVal(object target, string fieldName, object val)
        {
            if (target == null) return;
            FieldInfo fi = target.GetType().GetField(fieldName, BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance);
            if (fi != null) fi.SetValue(target, val);
        }

        private static string GetDefaultTemplatePath()
        {
            return @"C:\Tools\eta-mcp\template.etax";
        }

        public static string EnsureTemplate(string templateSourcePath)
        {
            string tplPath = GetDefaultTemplatePath();
            if (File.Exists(tplPath)) return tplPath;

            EnsureEtaExeLoaded();

            List<string> candidates = new List<string>();
            if (!string.IsNullOrEmpty(templateSourcePath)) candidates.Add(templateSourcePath);
            candidates.Add(@"C:\Users\Th28\Desktop\TTNN\Mẫu Thực tập ngành nghề\BOCKHOILUONG.etax");
            candidates.Add(@"C:\Users\Th28\Desktop\Dự toán\1.etax");

            string src = null;
            for (int i = 0; i < candidates.Count; i++)
            {
                if (File.Exists(candidates[i])) { src = candidates[i]; break; }
            }
            if (src == null)
            {
                string desktop = Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory);
                if (Directory.Exists(desktop))
                {
                    string[] found = Directory.GetFiles(desktop, "*.etax", SearchOption.AllDirectories);
                    if (found.Length > 0) src = found[0];
                }
            }
            if (src == null)
            {
                throw new FileNotFoundException("No source .etax file found to build template.etax");
            }

            SaveObj saveObj = ISaveObj.open(src, false) as SaveObj;
            if (saveObj == null || saveObj.CongTrinh == null)
            {
                throw new InvalidDataException("Failed to open template source .etax: " + src);
            }

            object ct = saveObj.CongTrinh;
            IList hms = GetFieldVal(ct, "_HangMucs") as IList;
            if (hms != null && hms.Count > 0)
            {
                while (hms.Count > 1)
                {
                    hms.RemoveAt(hms.Count - 1);
                }
                object hm = hms[0];
                SetFieldVal(hm, "_TenHM", "Hạng mục 1");
                SetFieldVal(hm, "ChiPhiVatLieu", 0.0);
                SetFieldVal(hm, "ChiPhiNhanCong", 0.0);
                SetFieldVal(hm, "ChiPhiMay", 0.0);
                SetFieldVal(hm, "ChiPhiTrucTiep", 0.0);
                SetFieldVal(hm, "_CanPhanTichLai", true);

                object tl = GetFieldVal(hm, "_TLData");
                DataTable dt = GetFieldVal(tl, "_Data") as DataTable;
                if (dt != null) dt.Clear();
                SetFieldVal(tl, "ScrollMap", new int[0]);
                SetFieldVal(tl, "ScrollMapInv", new Hashtable());
            }

            string tplDir = Path.GetDirectoryName(tplPath);
            if (!Directory.Exists(tplDir)) Directory.CreateDirectory(tplDir);
            bool ok = ISaveObj.save(tplPath, saveObj, false);
            if (!ok) throw new IOException("Failed to save template.etax");
            return tplPath;
        }

        private static double ParseSepDouble(object val)
        {
            if (val == null || val == DBNull.Value) return 0.0;
            string s = Convert.ToString(val);
            if (string.IsNullOrEmpty(s)) return 0.0;
            int idx = s.IndexOf(Sep, StringComparison.Ordinal);
            if (idx >= 0) s = s.Substring(0, idx);
            s = s.Trim();
            if (string.IsNullOrEmpty(s)) return 0.0;
            double d;
            if (double.TryParse(s, NumberStyles.Any, CultureInfo.InvariantCulture, out d)) return d;
            if (double.TryParse(s, out d)) return d;
            return 0.0;
        }

        private static string FmtNum(double d)
        {
            return d.ToString("0.################", CultureInfo.InvariantCulture);
        }

        private static SaveObj LoadEtaxSaveObj(string path)
        {
            if (string.IsNullOrEmpty(path) || !File.Exists(path))
            {
                throw new FileNotFoundException(".etax file not found: " + path);
            }
            EnsureEtaExeLoaded();
            SaveObj saveObj = ISaveObj.open(path, false) as SaveObj;
            if (saveObj == null || saveObj.CongTrinh == null)
            {
                throw new InvalidDataException("Failed to open .etax file: " + path);
            }
            return saveObj;
        }

        private static void SaveEtaxObj(string path, SaveObj saveObj, bool createBackup)
        {
            string dir = Path.GetDirectoryName(path);
            if (!string.IsNullOrEmpty(dir) && !Directory.Exists(dir))
            {
                Directory.CreateDirectory(dir);
            }
            if (createBackup && File.Exists(path))
            {
                File.Copy(path, path + ".bak", true);
            }
            bool ok = ISaveObj.save(path, saveObj, false);
            if (!ok)
            {
                throw new IOException("ISaveObj.save returned false for: " + path);
            }
        }

        private static object FindEtaxHangMuc(IList hms, string indexOrName, bool allowDefaultFirst)
        {
            if (hms == null || hms.Count == 0) return null;
            if (string.IsNullOrEmpty(indexOrName))
            {
                return allowDefaultFirst ? hms[0] : null;
            }
            int idx;
            if (int.TryParse(indexOrName, out idx))
            {
                if (idx >= 0 && idx < hms.Count) return hms[idx];
            }
            for (int i = 0; i < hms.Count; i++)
            {
                string ten = Convert.ToString(GetFieldVal(hms[i], "_TenHM") ?? "");
                if (string.Equals(ten, indexOrName, StringComparison.OrdinalIgnoreCase))
                {
                    return hms[i];
                }
            }
            return null;
        }

        private static void RebuildScrollMapAndTotals(object hm, DataTable dt)
        {
            int count = dt.Rows.Count;
            int[] map = new int[count];
            Hashtable inv = new Hashtable();
            double vl = 0, nc = 0, m = 0;
            int stt = 1;

            for (int i = 0; i < count; i++)
            {
                map[i] = i;
                inv[i] = i;
                DataRow r = dt.Rows[i];
                string ma = Convert.ToString(r["MSCV"] ?? "").Trim();
                string ten = Convert.ToString(r["TenCV"] ?? "").Trim();
                if (!string.IsNullOrEmpty(ma))
                {
                    r["STT"] = stt++;
                }
                if (!string.IsNullOrEmpty(ma) || !string.IsNullOrEmpty(ten))
                {
                    vl += EtaDbService.ToDouble(r["GTVL"]);
                    nc += EtaDbService.ToDouble(r["GTNC"]);
                    m += EtaDbService.ToDouble(r["GTM"]);
                }
                r["RowIndex"] = i + 5;
                r["RowID"] = i + 5;
            }

            object tl = GetFieldVal(hm, "_TLData");
            SetFieldVal(tl, "ScrollMap", map);
            SetFieldVal(tl, "ScrollMapInv", inv);
            SetFieldVal(hm, "_CanPhanTichLai", true);
            SetFieldVal(hm, "ChiPhiVatLieu", Math.Round(vl, 2));
            SetFieldVal(hm, "ChiPhiNhanCong", Math.Round(nc, 2));
            SetFieldVal(hm, "ChiPhiMay", Math.Round(m, 2));
            SetFieldVal(hm, "ChiPhiTrucTiep", Math.Round(vl + nc + m, 2));
        }

        private static void PopulateDataRow(
            DataRow r,
            int rowIdx,
            int stt,
            string ma,
            string ten,
            string donVi,
            double kl,
            double dgVl,
            double dgVlp,
            double dgNc,
            double dgM,
            double hsVl,
            double hsNc,
            double hsM,
            string tinhTp,
            string tenDg)
        {
            int excelRow = rowIdx + 6;
            string klStr = FmtNum(kl);
            string vlStr = FmtNum(dgVl);
            string vlpStr = FmtNum(dgVlp);
            string ncStr = FmtNum(dgNc);
            string mStr = FmtNum(dgM);

            r["State"] = "";
            r["STT"] = stt;
            r["MSCV"] = ma ?? "";
            r["TenCV"] = ten ?? "";
            r["DVTinh"] = donVi ?? "";
            r["TenCK"] = "";
            r["SoCK"] = Sep;
            r["Dai"] = Sep;
            r["Rong"] = Sep;
            r["Cao"] = Sep;
            r["HSPhu"] = Sep;
            r["KLPhu"] = "0" + Sep + "0";
            r["KL"] = klStr + Sep + klStr;
            r["DGVL"] = vlStr + Sep + "=" + vlStr + "*V" + excelRow;
            r["DGVLp"] = vlpStr + Sep + "=" + vlpStr + "*V" + excelRow;
            r["DGNC"] = ncStr + Sep + "=" + ncStr + "*W" + excelRow;
            r["DGM"] = mStr + Sep + "=" + mStr + "*X" + excelRow;
            r["GTVL"] = Math.Round(kl * dgVl * hsVl, 4);
            r["GTVLp"] = Math.Round(kl * dgVlp * hsVl, 4);
            r["GTNC"] = Math.Round(kl * dgNc * hsNc, 4);
            r["GTM"] = Math.Round(kl * dgM * hsM, 4);
            r["HSVL"] = hsVl;
            r["HSNC"] = hsNc;
            r["HSM"] = hsM;
            r["RowIndex"] = rowIdx + 5;
            r["Height"] = 0;
            r["TenTinh"] = tinhTp ?? "";
            r["TenDG"] = tenDg ?? "";
            string dgSummary = string.Format(CultureInfo.InvariantCulture, "{0};{1};{2};{3}", vlStr, vlpStr, ncStr, mStr);
            r["DG_Goc"] = dgSummary;
            r["DG_TB"] = dgSummary;
            r["DG_HT"] = dgSummary;
            r["VTs"] = "";
            r["TienDo"] = "";
            r["DGChietTinh"] = "";
            r["Infos"] = "";
            r["Field3"] = "";
            r["MoreInfo"] = "";
            r["RowID"] = rowIdx + 5;
        }

        private static double GetDoubleTok(JObject obj, string key, double defVal)
        {
            JToken tok;
            if (obj != null && obj.TryGetValue(key, StringComparison.OrdinalIgnoreCase, out tok) && tok != null && tok.Type != JTokenType.Null)
            {
                double v;
                if (double.TryParse(tok.ToString(), NumberStyles.Any, CultureInfo.InvariantCulture, out v)) return v;
                if (double.TryParse(tok.ToString(), out v)) return v;
            }
            return defVal;
        }

        private static string GetStrTok(JObject obj, string key, string defVal)
        {
            JToken tok;
            if (obj != null && obj.TryGetValue(key, StringComparison.OrdinalIgnoreCase, out tok) && tok != null && tok.Type != JTokenType.Null)
            {
                return tok.ToString();
            }
            return defVal;
        }

        public static Dictionary<string, object> OpenEtax(string path)
        {
            SaveObj saveObj = LoadEtaxSaveObj(path);
            object ct = saveObj.CongTrinh;
            IList hms = GetFieldVal(ct, "_HangMucs") as IList;

            List<Dictionary<string, object>> hmList = new List<Dictionary<string, object>>();
            if (hms != null)
            {
                for (int i = 0; i < hms.Count; i++)
                {
                    object hm = hms[i];
                    string tenHm = Convert.ToString(GetFieldVal(hm, "_TenHM") ?? ("Hạng mục " + (i + 1)));
                    object tl = GetFieldVal(hm, "_TLData");
                    DataTable dt = GetFieldVal(tl, "_Data") as DataTable;

                    int itemCount = 0;
                    double vl = 0, nc = 0, m = 0;
                    if (dt != null)
                    {
                        for (int r = 0; r < dt.Rows.Count; r++)
                        {
                            DataRow row = dt.Rows[r];
                            string ma = Convert.ToString(row["MSCV"] ?? "").Trim();
                            string ten = Convert.ToString(row["TenCV"] ?? "").Trim();
                            if (string.IsNullOrEmpty(ma) && string.IsNullOrEmpty(ten)) continue;
                            if (!string.IsNullOrEmpty(ma)) itemCount++;
                            vl += EtaDbService.ToDouble(row["GTVL"]);
                            nc += EtaDbService.ToDouble(row["GTNC"]);
                            m += EtaDbService.ToDouble(row["GTM"]);
                        }
                    }

                    Dictionary<string, object> hmInfo = new Dictionary<string, object>();
                    hmInfo["index"] = i;
                    hmInfo["id"] = "HM" + (i + 1);
                    hmInfo["name"] = tenHm;
                    hmInfo["item_count"] = itemCount;
                    hmInfo["total_vl"] = Math.Round(vl, 2);
                    hmInfo["total_nc"] = Math.Round(nc, 2);
                    hmInfo["total_m"] = Math.Round(m, 2);
                    hmInfo["total_direct"] = Math.Round(vl + nc + m, 2);
                    hmList.Add(hmInfo);
                }
            }

            Dictionary<string, object> res = new Dictionary<string, object>();
            res["path"] = path;
            res["format"] = "etax";
            res["check_file_ok"] = aPublic.CheckFileOK(path, 16);
            res["hang_muc_count"] = hmList.Count;
            res["hang_muc"] = hmList;
            return res;
        }

        public static Dictionary<string, object> GetEtaxBoq(string path, string hangMucIndexOrName, int offset, int limit)
        {
            if (offset < 0) offset = 0;
            if (limit <= 0) limit = 100;
            if (limit > 500) limit = 500;

            SaveObj saveObj = LoadEtaxSaveObj(path);
            IList hms = GetFieldVal(saveObj.CongTrinh, "_HangMucs") as IList;
            object hm = FindEtaxHangMuc(hms, hangMucIndexOrName, true);
            if (hm == null) throw new ArgumentException("HangMuc not found: " + hangMucIndexOrName);

            string tenHm = Convert.ToString(GetFieldVal(hm, "_TenHM") ?? "");
            object tl = GetFieldVal(hm, "_TLData");
            DataTable dt = GetFieldVal(tl, "_Data") as DataTable;

            List<DataRow> workRows = new List<DataRow>();
            if (dt != null)
            {
                for (int r = 0; r < dt.Rows.Count; r++)
                {
                    DataRow row = dt.Rows[r];
                    string ma = Convert.ToString(row["MSCV"] ?? "").Trim();
                    string ten = Convert.ToString(row["TenCV"] ?? "").Trim();
                    if (string.IsNullOrEmpty(ma) && string.IsNullOrEmpty(ten)) continue;
                    workRows.Add(row);
                }
            }

            int end = Math.Min(workRows.Count, offset + limit);
            List<Dictionary<string, object>> items = new List<Dictionary<string, object>>();
            for (int i = offset; i < end; i++)
            {
                DataRow row = workRows[i];
                Dictionary<string, object> obj = new Dictionary<string, object>();
                obj["stt"] = Convert.ToInt32(row["STT"] == DBNull.Value ? 0 : row["STT"]);
                obj["ma"] = Convert.ToString(row["MSCV"] ?? "");
                obj["ten"] = Convert.ToString(row["TenCV"] ?? "");
                obj["don_vi"] = Convert.ToString(row["DVTinh"] ?? "");
                obj["kl"] = ParseSepDouble(row["KL"]);
                obj["dg_vl"] = ParseSepDouble(row["DGVL"]);
                obj["dg_vlp"] = ParseSepDouble(row["DGVLp"]);
                obj["dg_nc"] = ParseSepDouble(row["DGNC"]);
                obj["dg_m"] = ParseSepDouble(row["DGM"]);
                obj["tt_vl"] = EtaDbService.ToDouble(row["GTVL"]);
                obj["tt_vlp"] = EtaDbService.ToDouble(row["GTVLp"]);
                obj["tt_nc"] = EtaDbService.ToDouble(row["GTNC"]);
                obj["tt_m"] = EtaDbService.ToDouble(row["GTM"]);
                obj["hs_vl"] = EtaDbService.ToDouble(row["HSVL"]);
                obj["hs_nc"] = EtaDbService.ToDouble(row["HSNC"]);
                obj["hs_m"] = EtaDbService.ToDouble(row["HSM"]);
                obj["ten_dg"] = Convert.ToString(row["TenDG"] ?? "");
                items.Add(obj);
            }

            Dictionary<string, object> res = new Dictionary<string, object>();
            res["hang_muc"] = tenHm;
            res["format"] = "etax";
            res["total_items"] = workRows.Count;
            res["offset"] = offset;
            res["returned"] = items.Count;
            res["items"] = items;
            return res;
        }

        private static List<string> ResolveLookupFiles(string dgexPath, string tinhTp)
        {
            List<string> list = new List<string>();
            if (!string.IsNullOrEmpty(dgexPath))
            {
                try { list.AddRange(EtaDbService.ResolveDgexFiles(dgexPath, null)); } catch { }
            }
            if (!string.IsNullOrEmpty(tinhTp) && !string.Equals(dgexPath, tinhTp, StringComparison.OrdinalIgnoreCase))
            {
                try { list.AddRange(EtaDbService.ResolveDgexFiles(tinhTp, null)); } catch { }
            }
            // Fallback to DinhMuc if still needed
            try { list.AddRange(EtaDbService.ResolveDgexFiles("DinhMuc", null)); } catch { }
            return list;
        }

        public static Dictionary<string, object> CreateEtax(
            string path,
            string projectName,
            string tinhTp,
            JArray hangMucArr,
            string dgexPath,
            bool overwrite,
            string templateSourcePath)
        {
            if (string.IsNullOrEmpty(path)) throw new ArgumentException("path is required");
            if (File.Exists(path) && !overwrite)
            {
                throw new IOException("File already exists (set overwrite=true to replace): " + path);
            }

            string tplPath = EnsureTemplate(templateSourcePath);
            SaveObj saveObj = LoadEtaxSaveObj(tplPath);
            IList hms = GetFieldVal(saveObj.CongTrinh, "_HangMucs") as IList;
            if (hms == null || hms.Count == 0)
            {
                throw new InvalidDataException("template.etax has no HangMuc");
            }

            List<string> lookupFiles = ResolveLookupFiles(dgexPath, tinhTp);

            // Use first HangMuc from template (for single or first HM)
            object hm = hms[0];
            object tl = GetFieldVal(hm, "_TLData");
            DataTable dt = GetFieldVal(tl, "_Data") as DataTable;
            dt.Clear();

            string hmName = "Hạng mục 1";
            int globalRow = 0;
            int sttCounter = 1;

            if (hangMucArr != null && hangMucArr.Count > 0)
            {
                JObject firstHm = hangMucArr[0] as JObject;
                if (firstHm != null)
                {
                    hmName = GetStrTok(firstHm, "name", hmName);
                }

                for (int h = 0; h < hangMucArr.Count; h++)
                {
                    JObject hmObj = hangMucArr[h] as JObject;
                    if (hmObj == null) continue;
                    JArray items = hmObj["items"] as JArray;
                    if (items == null) continue;

                    for (int k = 0; k < items.Count; k++)
                    {
                        JObject itemObj = items[k] as JObject;
                        if (itemObj == null) continue;

                        string ma = GetStrTok(itemObj, "ma", "");
                        string ten = GetStrTok(itemObj, "ten", "");
                        string donVi = GetStrTok(itemObj, "don_vi", "");
                        double kl = GetDoubleTok(itemObj, "kl", 0.0);
                        double dgVl = GetDoubleTok(itemObj, "dg_vl", -1);
                        double dgVlp = GetDoubleTok(itemObj, "dg_vlp", -1);
                        double dgNc = GetDoubleTok(itemObj, "dg_nc", -1);
                        double dgM = GetDoubleTok(itemObj, "dg_m", -1);
                        double hsVl = GetDoubleTok(itemObj, "hs_vl", 1.0);
                        double hsNc = GetDoubleTok(itemObj, "hs_nc", 1.0);
                        double hsM = GetDoubleTok(itemObj, "hs_m", 1.0);
                        string tenDg = GetStrTok(itemObj, "ten_dg", "");

                        if ((string.IsNullOrEmpty(ten) || dgVl <= 0 && dgNc <= 0 && dgM <= 0) &&
                            !string.IsNullOrEmpty(ma) && !string.Equals(ma, "TT", StringComparison.OrdinalIgnoreCase) &&
                            lookupFiles.Count > 0)
                        {
                            Dictionary<string, object> dbRow = EtaDbService.LookupSingleCongTac(lookupFiles, ma);
                            if (dbRow != null)
                            {
                                if (string.IsNullOrEmpty(ten)) ten = Convert.ToString(dbRow["name"]);
                                if (string.IsNullOrEmpty(donVi)) donVi = Convert.ToString(dbRow["unit"]);
                                if (dgVl <= 0) dgVl = EtaDbService.ToDouble(dbRow["gia_vl"]);
                                if (dgVlp <= 0) dgVlp = EtaDbService.ToDouble(dbRow["gia_vlp"]);
                                if (dgNc <= 0) dgNc = EtaDbService.ToDouble(dbRow["gia_nc"]);
                                if (dgM <= 0) dgM = EtaDbService.ToDouble(dbRow["gia_m"]);
                                if (string.IsNullOrEmpty(tenDg)) tenDg = Path.GetFileNameWithoutExtension(Convert.ToString(dbRow["source_file"]));
                            }
                        }

                        if (dgVl < 0) dgVl = 0;
                        if (dgVlp < 0) dgVlp = 0;
                        if (dgNc < 0) dgNc = 0;
                        if (dgM < 0) dgM = 0;

                        DataRow nr = dt.NewRow();
                        PopulateDataRow(nr, globalRow, sttCounter++, ma, ten, donVi, kl, dgVl, dgVlp, dgNc, dgM, hsVl, hsNc, hsM, tinhTp, tenDg);
                        dt.Rows.Add(nr);
                        globalRow++;
                    }
                }
            }

            SetFieldVal(hm, "_TenHM", hmName);
            RebuildScrollMapAndTotals(hm, dt);
            SaveEtaxObj(path, saveObj, overwrite);

            return OpenEtax(path);
        }

        public static Dictionary<string, object> UpsertEtaxItems(
            string path,
            string hangMucIndexOrName,
            JArray itemsArr,
            JArray deleteSttsArr,
            string dgexPath)
        {
            SaveObj saveObj = LoadEtaxSaveObj(path);
            IList hms = GetFieldVal(saveObj.CongTrinh, "_HangMucs") as IList;
            object hm = FindEtaxHangMuc(hms, hangMucIndexOrName, true);
            if (hm == null) throw new ArgumentException("HangMuc not found: " + hangMucIndexOrName);

            object tl = GetFieldVal(hm, "_TLData");
            DataTable dt = GetFieldVal(tl, "_Data") as DataTable;
            List<string> lookupFiles = ResolveLookupFiles(dgexPath, null);

            int deleted = 0;
            if (deleteSttsArr != null && deleteSttsArr.Count > 0)
            {
                HashSet<int> toDel = new HashSet<int>();
                for (int i = 0; i < deleteSttsArr.Count; i++)
                {
                    int stt;
                    if (int.TryParse(deleteSttsArr[i].ToString(), out stt)) toDel.Add(stt);
                }
                for (int r = dt.Rows.Count - 1; r >= 0; r--)
                {
                    int rStt = Convert.ToInt32(dt.Rows[r]["STT"] == DBNull.Value ? 0 : dt.Rows[r]["STT"]);
                    if (toDel.Contains(rStt))
                    {
                        dt.Rows.RemoveAt(r);
                        deleted++;
                    }
                }
            }

            int updated = 0, added = 0;
            if (itemsArr != null)
            {
                for (int i = 0; i < itemsArr.Count; i++)
                {
                    JObject itemObj = itemsArr[i] as JObject;
                    if (itemObj == null) continue;

                    string matchBy = GetStrTok(itemObj, "match_by", "");
                    int targetStt = (int)GetDoubleTok(itemObj, "stt", -1);
                    string targetMa = GetStrTok(itemObj, "ma", "");

                    DataRow matchRow = null;
                    if (string.Equals(matchBy, "stt", StringComparison.OrdinalIgnoreCase) && targetStt > 0)
                    {
                        for (int r = 0; r < dt.Rows.Count; r++)
                        {
                            int rStt = Convert.ToInt32(dt.Rows[r]["STT"] == DBNull.Value ? 0 : dt.Rows[r]["STT"]);
                            if (rStt == targetStt) { matchRow = dt.Rows[r]; break; }
                        }
                    }
                    else if (string.Equals(matchBy, "ma", StringComparison.OrdinalIgnoreCase) && !string.IsNullOrEmpty(targetMa))
                    {
                        for (int r = 0; r < dt.Rows.Count; r++)
                        {
                            string rMa = Convert.ToString(dt.Rows[r]["MSCV"] ?? "");
                            if (string.Equals(rMa, targetMa, StringComparison.OrdinalIgnoreCase)) { matchRow = dt.Rows[r]; break; }
                        }
                    }

                    bool isNew = (matchRow == null);
                    if (isNew) matchRow = dt.NewRow();

                    string ma = GetStrTok(itemObj, "ma", isNew ? "" : Convert.ToString(matchRow["MSCV"] ?? ""));
                    string ten = GetStrTok(itemObj, "ten", isNew ? "" : Convert.ToString(matchRow["TenCV"] ?? ""));
                    string donVi = GetStrTok(itemObj, "don_vi", isNew ? "" : Convert.ToString(matchRow["DVTinh"] ?? ""));
                    double kl = GetDoubleTok(itemObj, "kl", isNew ? 0.0 : ParseSepDouble(matchRow["KL"]));
                    double dgVl = GetDoubleTok(itemObj, "dg_vl", isNew ? -1 : ParseSepDouble(matchRow["DGVL"]));
                    double dgVlp = GetDoubleTok(itemObj, "dg_vlp", isNew ? -1 : ParseSepDouble(matchRow["DGVLp"]));
                    double dgNc = GetDoubleTok(itemObj, "dg_nc", isNew ? -1 : ParseSepDouble(matchRow["DGNC"]));
                    double dgM = GetDoubleTok(itemObj, "dg_m", isNew ? -1 : ParseSepDouble(matchRow["DGM"]));
                    double hsVl = GetDoubleTok(itemObj, "hs_vl", isNew ? 1.0 : EtaDbService.ToDouble(matchRow["HSVL"]));
                    double hsNc = GetDoubleTok(itemObj, "hs_nc", isNew ? 1.0 : EtaDbService.ToDouble(matchRow["HSNC"]));
                    double hsM = GetDoubleTok(itemObj, "hs_m", isNew ? 1.0 : EtaDbService.ToDouble(matchRow["HSM"]));
                    string tenDg = GetStrTok(itemObj, "ten_dg", isNew ? "" : Convert.ToString(matchRow["TenDG"] ?? ""));

                    if ((string.IsNullOrEmpty(ten) || (dgVl < 0 && dgNc < 0 && dgM < 0)) &&
                        !string.IsNullOrEmpty(ma) && lookupFiles.Count > 0)
                    {
                        Dictionary<string, object> dbRow = EtaDbService.LookupSingleCongTac(lookupFiles, ma);
                        if (dbRow != null)
                        {
                            if (string.IsNullOrEmpty(ten)) ten = Convert.ToString(dbRow["name"]);
                            if (string.IsNullOrEmpty(donVi)) donVi = Convert.ToString(dbRow["unit"]);
                            if (dgVl < 0) dgVl = EtaDbService.ToDouble(dbRow["gia_vl"]);
                            if (dgVlp < 0) dgVlp = EtaDbService.ToDouble(dbRow["gia_vlp"]);
                            if (dgNc < 0) dgNc = EtaDbService.ToDouble(dbRow["gia_nc"]);
                            if (dgM < 0) dgM = EtaDbService.ToDouble(dbRow["gia_m"]);
                            if (string.IsNullOrEmpty(tenDg)) tenDg = Path.GetFileNameWithoutExtension(Convert.ToString(dbRow["source_file"]));
                        }
                    }

                    if (dgVl < 0) dgVl = 0;
                    if (dgVlp < 0) dgVlp = 0;
                    if (dgNc < 0) dgNc = 0;
                    if (dgM < 0) dgM = 0;

                    int rowIdx = isNew ? dt.Rows.Count : dt.Rows.IndexOf(matchRow);
                    PopulateDataRow(matchRow, rowIdx, rowIdx + 1, ma, ten, donVi, kl, dgVl, dgVlp, dgNc, dgM, hsVl, hsNc, hsM, "", tenDg);
                    if (isNew)
                    {
                        dt.Rows.Add(matchRow);
                        added++;
                    }
                    else
                    {
                        updated++;
                    }
                }
            }

            RebuildScrollMapAndTotals(hm, dt);
            SaveEtaxObj(path, saveObj, true);

            Dictionary<string, object> res = new Dictionary<string, object>();
            res["path"] = path;
            res["format"] = "etax";
            res["hang_muc"] = Convert.ToString(GetFieldVal(hm, "_TenHM") ?? "");
            res["added"] = added;
            res["updated"] = updated;
            res["deleted"] = deleted;
            res["total_items"] = dt.Rows.Count;
            res["total_direct"] = EtaDbService.ToDouble(GetFieldVal(hm, "ChiPhiTrucTiep"));
            return res;
        }

        public static Dictionary<string, object> ConvertEtaToEtax(
            string etaPath,
            string etaxPath,
            string dgexPath,
            string tinhTp,
            bool overwrite)
        {
            CongTrinh ct = EtaProjectService.LoadCongTrinh(etaPath);
            if (string.IsNullOrEmpty(etaxPath))
            {
                etaxPath = Path.ChangeExtension(etaPath, ".etax");
            }
            if (string.IsNullOrEmpty(tinhTp)) tinhTp = ct.TinhTP;

            JArray hmArr = new JArray();
            for (int h = 0; h < ct.HMuc.Count; h++)
            {
                HangMuc hm = ct.HMuc[h];
                JObject hmObj = new JObject();
                hmObj["id"] = hm.Id;
                hmObj["name"] = hm.Name;
                JArray items = new JArray();

                if (hm.CViecs != null)
                {
                    for (int k = 0; k < hm.CViecs.Count; k++)
                    {
                        CongViec cv = hm.CViecs[k];
                        JObject item = new JObject();
                        item["ma"] = cv.Ma ?? "";
                        item["ten"] = cv.Ten ?? "";
                        item["don_vi"] = cv.DonVi ?? "";
                        item["kl"] = cv.KL;
                        if (cv.DGVL > 0) item["dg_vl"] = cv.DGVL;
                        if (cv.DGVLp > 0) item["dg_vlp"] = cv.DGVLp;
                        if (cv.DGNC > 0) item["dg_nc"] = cv.DGNC;
                        if (cv.DGM > 0) item["dg_m"] = cv.DGM;
                        item["hs_vl"] = cv.HSVL > 0 ? cv.HSVL : 1.0;
                        item["hs_nc"] = cv.HSNC > 0 ? cv.HSNC : 1.0;
                        item["hs_m"] = cv.HSM > 0 ? cv.HSM : 1.0;
                        if (!string.IsNullOrEmpty(cv.TenDG)) item["ten_dg"] = cv.TenDG;
                        items.Add(item);
                    }
                }
                hmObj["items"] = items;
                hmArr.Add(hmObj);
            }

            return CreateEtax(etaxPath, ct.Name, tinhTp, hmArr, dgexPath, overwrite, null);
        }
    }
}
