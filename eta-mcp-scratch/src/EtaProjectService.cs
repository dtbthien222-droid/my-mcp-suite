using System;
using System.Collections.Generic;
using System.Data;
using System.IO;
using ETADat;
using ETAIO;
using Newtonsoft.Json.Linq;

namespace EtaMcp
{
    public static class EtaProjectService
    {
        public static CongTrinh LoadCongTrinh(string path)
        {
            if (string.IsNullOrEmpty(path) || !File.Exists(path))
            {
                throw new FileNotFoundException(".eta file not found: " + path);
            }

            CongTrinh ct = null;
            try
            {
                ct = SaveObj.open(path);
            }
            catch
            {
                ct = null;
            }

            if (ct == null)
            {
                ct = FileIO.OpenCTrinh(path);
            }
            if (ct == null)
            {
                throw new InvalidDataException("Failed to deserialize .eta file: " + path);
            }
            if (ct.HMuc == null) ct.HMuc = new List<HangMuc>();
            if (ct.UsrSet == null) ct.UsrSet = new UserSetting();
            return ct;
        }

        public static void SaveCongTrinh(string path, CongTrinh ct, bool createBackup)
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

            bool ok = SaveObj.save(path, ct);
            if (!ok)
            {
                ok = FileIO.SaveCTrinh(path, ct);
            }
            if (!ok && !File.Exists(path))
            {
                throw new IOException("Failed to save .eta file: " + path);
            }
        }

        public static HangMuc FindHangMuc(CongTrinh ct, string indexOrName, bool allowDefaultFirst)
        {
            if (ct.HMuc == null || ct.HMuc.Count == 0) return null;

            if (string.IsNullOrEmpty(indexOrName))
            {
                return allowDefaultFirst ? ct.HMuc[0] : null;
            }

            int idx;
            if (int.TryParse(indexOrName, out idx))
            {
                if (idx >= 0 && idx < ct.HMuc.Count) return ct.HMuc[idx];
            }

            for (int i = 0; i < ct.HMuc.Count; i++)
            {
                if (string.Equals(ct.HMuc[i].Name, indexOrName, StringComparison.OrdinalIgnoreCase) ||
                    string.Equals(ct.HMuc[i].Id, indexOrName, StringComparison.OrdinalIgnoreCase))
                {
                    return ct.HMuc[i];
                }
            }
            return null;
        }

        private static double GetDoubleToken(JObject obj, string key, double defVal)
        {
            JToken tok;
            if (obj != null && obj.TryGetValue(key, StringComparison.OrdinalIgnoreCase, out tok) && tok != null && tok.Type != JTokenType.Null)
            {
                double v;
                if (double.TryParse(tok.ToString(), out v)) return v;
            }
            return defVal;
        }

        private static int GetIntToken(JObject obj, string key, int defVal)
        {
            JToken tok;
            if (obj != null && obj.TryGetValue(key, StringComparison.OrdinalIgnoreCase, out tok) && tok != null && tok.Type != JTokenType.Null)
            {
                int v;
                if (int.TryParse(tok.ToString(), out v)) return v;
            }
            return defVal;
        }

        private static string GetStringToken(JObject obj, string key, string defVal)
        {
            JToken tok;
            if (obj != null && obj.TryGetValue(key, StringComparison.OrdinalIgnoreCase, out tok) && tok != null && tok.Type != JTokenType.Null)
            {
                return tok.ToString();
            }
            return defVal;
        }

        private static void RecalcCongViec(CongViec cv)
        {
            if (cv.HSVL == 0) cv.HSVL = 1.0;
            if (cv.HSNC == 0) cv.HSNC = 1.0;
            if (cv.HSM == 0) cv.HSM = 1.0;

            cv.TTVL = Math.Round(cv.KL * cv.DGVL * cv.HSVL, 4);
            cv.TTVLp = Math.Round(cv.KL * cv.DGVLp * cv.HSVL, 4);
            cv.TTNC = Math.Round(cv.KL * cv.DGNC * cv.HSNC, 4);
            cv.TTM = Math.Round(cv.KL * cv.DGM * cv.HSM, 4);
        }

        private static void PopulateFromJObject(CongViec cv, JObject itemObj, List<string> lookupFiles)
        {
            string ma = GetStringToken(itemObj, "ma", cv.Ma);
            if (!string.IsNullOrEmpty(ma)) cv.Ma = ma;

            string ten = GetStringToken(itemObj, "ten", null);
            string donVi = GetStringToken(itemObj, "don_vi", null);
            double dgVl = GetDoubleToken(itemObj, "dg_vl", -1);
            double dgVlp = GetDoubleToken(itemObj, "dg_vlp", -1);
            double dgNc = GetDoubleToken(itemObj, "dg_nc", -1);
            double dgM = GetDoubleToken(itemObj, "dg_m", -1);

            if ((string.IsNullOrEmpty(ten) || dgVl < 0 || dgNc < 0 || dgM < 0) &&
                !string.IsNullOrEmpty(cv.Ma) && lookupFiles != null && lookupFiles.Count > 0)
            {
                Dictionary<string, object> dbRow = EtaDbService.LookupSingleCongTac(lookupFiles, cv.Ma);
                if (dbRow != null)
                {
                    if (string.IsNullOrEmpty(ten)) ten = Convert.ToString(dbRow["name"]);
                    if (string.IsNullOrEmpty(donVi)) donVi = Convert.ToString(dbRow["unit"]);
                    if (dgVl < 0) dgVl = EtaDbService.ToDouble(dbRow["gia_vl"]);
                    if (dgVlp < 0) dgVlp = EtaDbService.ToDouble(dbRow["gia_vlp"]);
                    if (dgNc < 0) dgNc = EtaDbService.ToDouble(dbRow["gia_nc"]);
                    if (dgM < 0) dgM = EtaDbService.ToDouble(dbRow["gia_m"]);
                    if (string.IsNullOrEmpty(cv.TenDG))
                    {
                        cv.TenDG = Path.GetFileNameWithoutExtension(Convert.ToString(dbRow["source_file"]));
                    }
                }
            }

            if (ten != null) cv.Ten = ten;
            if (donVi != null) cv.DonVi = donVi;
            if (dgVl >= 0) cv.DGVL = dgVl;
            if (dgVlp >= 0) cv.DGVLp = dgVlp;
            if (dgNc >= 0) cv.DGNC = dgNc;
            if (dgM >= 0) cv.DGM = dgM;

            string kyHieu = GetStringToken(itemObj, "ky_hieu_bv", null);
            if (kyHieu != null) cv.KyHieuBv = kyHieu;

            string tenCk = GetStringToken(itemObj, "ten_ck", null);
            if (tenCk != null) cv.TenCK = tenCk;

            double soCk = GetDoubleToken(itemObj, "so_ck", double.NaN);
            if (!double.IsNaN(soCk)) cv.SoCK = soCk;
            double dai = GetDoubleToken(itemObj, "dai", double.NaN);
            if (!double.IsNaN(dai)) cv.Dai = dai;
            double rong = GetDoubleToken(itemObj, "rong", double.NaN);
            if (!double.IsNaN(rong)) cv.Rong = rong;
            double cao = GetDoubleToken(itemObj, "cao", double.NaN);
            if (!double.IsNaN(cao)) cv.Cao = cao;
            double hsPhu = GetDoubleToken(itemObj, "hs_phu", double.NaN);
            if (!double.IsNaN(hsPhu)) cv.HSPhu = hsPhu;
            double klPhu = GetDoubleToken(itemObj, "kl_phu", double.NaN);
            if (!double.IsNaN(klPhu)) cv.KLPhu = klPhu;

            double kl = GetDoubleToken(itemObj, "kl", double.NaN);
            if (!double.IsNaN(kl)) cv.KL = kl;

            double hsVl = GetDoubleToken(itemObj, "hs_vl", double.NaN);
            if (!double.IsNaN(hsVl)) cv.HSVL = hsVl;
            double hsNc = GetDoubleToken(itemObj, "hs_nc", double.NaN);
            if (!double.IsNaN(hsNc)) cv.HSNC = hsNc;
            double hsM = GetDoubleToken(itemObj, "hs_m", double.NaN);
            if (!double.IsNaN(hsM)) cv.HSM = hsM;

            RecalcCongViec(cv);
        }

        private static void RecalcHangMuc(HangMuc hm)
        {
            double total = 0;
            if (hm.CViecs != null)
            {
                for (int i = 0; i < hm.CViecs.Count; i++)
                {
                    CongViec cv = hm.CViecs[i];
                    cv.STT = i + 1;
                    total += EtaDbService.ToDouble(cv.TTVL) + cv.TTNC + cv.TTM;
                }
            }
            hm.ChiPhiXDBeforeTax = Math.Round(total, 2);
            hm.GiaDuThau = Math.Round(total, 2);
            hm.GiaTriDuToan = Math.Round(total, 2);
        }

        public static Dictionary<string, object> CreateProject(
            string path,
            string projectName,
            string tinhTp,
            JArray selectedDonGiaArr,
            JArray hangMucArr,
            string dgexPath,
            bool overwrite)
        {
            if (string.IsNullOrEmpty(path)) throw new ArgumentException("path is required");
            if (File.Exists(path) && !overwrite)
            {
                throw new IOException("File already exists (set overwrite=true to replace): " + path);
            }

            List<string> lookupFiles = null;
            if (!string.IsNullOrEmpty(dgexPath))
            {
                lookupFiles = EtaDbService.ResolveDgexFiles(dgexPath, null);
            }
            else if (!string.IsNullOrEmpty(tinhTp))
            {
                try { lookupFiles = EtaDbService.ResolveDgexFiles(tinhTp, null); } catch { lookupFiles = null; }
            }

            CongTrinh ct = new CongTrinh();
            ct.UsrSet = new UserSetting();
            ct.Name = string.IsNullOrEmpty(projectName) ? Path.GetFileNameWithoutExtension(path) : projectName;
            ct.TinhTP = string.IsNullOrEmpty(tinhTp) ? "" : tinhTp;
            ct.SelectedDonGia = new List<string>();
            if (selectedDonGiaArr != null)
            {
                for (int i = 0; i < selectedDonGiaArr.Count; i++)
                {
                    ct.SelectedDonGia.Add(selectedDonGiaArr[i].ToString());
                }
            }
            ct.HMuc = new List<HangMuc>();

            if (hangMucArr != null)
            {
                for (int h = 0; h < hangMucArr.Count; h++)
                {
                    JObject hmObj = hangMucArr[h] as JObject;
                    if (hmObj == null) continue;

                    HangMuc hm = new HangMuc();
                    hm.Id = GetStringToken(hmObj, "id", "HM" + (h + 1));
                    hm.Name = GetStringToken(hmObj, "name", "Hạng mục " + (h + 1));
                    hm.CViecs = new List<CongViec>();

                    JArray items = hmObj["items"] as JArray;
                    if (items != null)
                    {
                        for (int k = 0; k < items.Count; k++)
                        {
                            JObject itemObj = items[k] as JObject;
                            if (itemObj == null) continue;
                            CongViec cv = new CongViec();
                            cv.STT = k + 1;
                            cv.HSVL = 1.0;
                            cv.HSNC = 1.0;
                            cv.HSM = 1.0;
                            PopulateFromJObject(cv, itemObj, lookupFiles);
                            hm.CViecs.Add(cv);
                        }
                    }
                    RecalcHangMuc(hm);
                    ct.HMuc.Add(hm);
                }
            }

            SaveCongTrinh(path, ct, overwrite);
            return OpenProject(path);
        }

        public static Dictionary<string, object> OpenProject(string path)
        {
            CongTrinh ct = LoadCongTrinh(path);
            List<Dictionary<string, object>> hmList = new List<Dictionary<string, object>>();

            for (int i = 0; i < ct.HMuc.Count; i++)
            {
                HangMuc hm = ct.HMuc[i];
                double vl = 0, nc = 0, m = 0;
                int cnt = (hm.CViecs != null) ? hm.CViecs.Count : 0;
                if (hm.CViecs != null)
                {
                    for (int j = 0; j < hm.CViecs.Count; j++)
                    {
                        vl += EtaDbService.ToDouble(hm.CViecs[j].TTVL);
                        nc += hm.CViecs[j].TTNC;
                        m += hm.CViecs[j].TTM;
                    }
                }

                Dictionary<string, object> hmInfo = new Dictionary<string, object>();
                hmInfo["index"] = i;
                hmInfo["id"] = hm.Id;
                hmInfo["name"] = hm.Name;
                hmInfo["item_count"] = cnt;
                hmInfo["total_vl"] = Math.Round(vl, 2);
                hmInfo["total_nc"] = Math.Round(nc, 2);
                hmInfo["total_m"] = Math.Round(m, 2);
                hmInfo["total_direct"] = Math.Round(vl + nc + m, 2);
                hmList.Add(hmInfo);
            }

            Dictionary<string, object> res = new Dictionary<string, object>();
            res["path"] = path;
            res["name"] = ct.Name;
            res["tinh_tp"] = ct.TinhTP;
            res["selected_don_gia"] = ct.SelectedDonGia;
            res["hang_muc_count"] = hmList.Count;
            res["hang_muc"] = hmList;
            return res;
        }

        public static Dictionary<string, object> GetBoq(string path, string hangMucIndexOrName, int offset, int limit)
        {
            if (offset < 0) offset = 0;
            if (limit <= 0) limit = 100;
            if (limit > 500) limit = 500;

            CongTrinh ct = LoadCongTrinh(path);
            HangMuc hm = FindHangMuc(ct, hangMucIndexOrName, true);
            if (hm == null)
            {
                throw new ArgumentException("HangMuc not found: " + hangMucIndexOrName);
            }

            List<CongViec> all = hm.CViecs ?? new List<CongViec>();
            int end = Math.Min(all.Count, offset + limit);
            List<Dictionary<string, object>> rows = new List<Dictionary<string, object>>();

            for (int i = offset; i < end; i++)
            {
                CongViec cv = all[i];
                Dictionary<string, object> r = new Dictionary<string, object>();
                r["stt"] = cv.STT;
                r["ky_hieu_bv"] = cv.KyHieuBv;
                r["ma"] = cv.Ma;
                r["ten"] = cv.Ten;
                r["don_vi"] = cv.DonVi;
                r["ten_ck"] = cv.TenCK;
                r["so_ck"] = cv.SoCK;
                r["dai"] = cv.Dai;
                r["rong"] = cv.Rong;
                r["cao"] = cv.Cao;
                r["hs_phu"] = cv.HSPhu;
                r["kl_phu"] = cv.KLPhu;
                r["kl"] = cv.KL;
                r["dg_vl"] = cv.DGVL;
                r["dg_vlp"] = cv.DGVLp;
                r["dg_nc"] = cv.DGNC;
                r["dg_m"] = cv.DGM;
                r["tt_vl"] = EtaDbService.ToDouble(cv.TTVL);
                r["tt_vlp"] = cv.TTVLp;
                r["tt_nc"] = cv.TTNC;
                r["tt_m"] = cv.TTM;
                r["hs_vl"] = cv.HSVL;
                r["hs_nc"] = cv.HSNC;
                r["hs_m"] = cv.HSM;
                r["ten_dg"] = cv.TenDG;
                rows.Add(r);
            }

            Dictionary<string, object> res = new Dictionary<string, object>();
            res["hang_muc"] = hm.Name;
            res["total_items"] = all.Count;
            res["offset"] = offset;
            res["returned"] = rows.Count;
            res["items"] = rows;
            return res;
        }

        public static Dictionary<string, object> UpsertItems(
            string path,
            string hangMucIndexOrName,
            JArray itemsArr,
            JArray deleteSttsArr,
            string dgexPath,
            bool createHangMucIfMissing)
        {
            CongTrinh ct = LoadCongTrinh(path);
            HangMuc hm = FindHangMuc(ct, hangMucIndexOrName, true);
            if (hm == null)
            {
                if (!createHangMucIfMissing)
                {
                    throw new ArgumentException("HangMuc not found: " + hangMucIndexOrName);
                }
                hm = new HangMuc();
                hm.Id = "HM" + (ct.HMuc.Count + 1);
                hm.Name = string.IsNullOrEmpty(hangMucIndexOrName) ? ("Hạng mục " + (ct.HMuc.Count + 1)) : hangMucIndexOrName;
                hm.CViecs = new List<CongViec>();
                ct.HMuc.Add(hm);
            }
            if (hm.CViecs == null) hm.CViecs = new List<CongViec>();

            List<string> lookupFiles = null;
            if (!string.IsNullOrEmpty(dgexPath))
            {
                lookupFiles = EtaDbService.ResolveDgexFiles(dgexPath, null);
            }
            else if (!string.IsNullOrEmpty(ct.TinhTP))
            {
                try { lookupFiles = EtaDbService.ResolveDgexFiles(ct.TinhTP, null); } catch { lookupFiles = null; }
            }

            int deleted = 0;
            if (deleteSttsArr != null && deleteSttsArr.Count > 0)
            {
                HashSet<int> toDelete = new HashSet<int>();
                for (int i = 0; i < deleteSttsArr.Count; i++)
                {
                    int stt;
                    if (int.TryParse(deleteSttsArr[i].ToString(), out stt)) toDelete.Add(stt);
                }
                for (int i = hm.CViecs.Count - 1; i >= 0; i--)
                {
                    if (toDelete.Contains(hm.CViecs[i].STT))
                    {
                        hm.CViecs.RemoveAt(i);
                        deleted++;
                    }
                }
            }

            int updated = 0;
            int added = 0;
            if (itemsArr != null)
            {
                for (int i = 0; i < itemsArr.Count; i++)
                {
                    JObject itemObj = itemsArr[i] as JObject;
                    if (itemObj == null) continue;

                    string matchBy = GetStringToken(itemObj, "match_by", "");
                    int targetStt = GetIntToken(itemObj, "stt", -1);
                    string targetMa = GetStringToken(itemObj, "ma", "");

                    CongViec existing = null;
                    if (string.Equals(matchBy, "stt", StringComparison.OrdinalIgnoreCase) && targetStt > 0)
                    {
                        for (int k = 0; k < hm.CViecs.Count; k++)
                        {
                            if (hm.CViecs[k].STT == targetStt) { existing = hm.CViecs[k]; break; }
                        }
                    }
                    else if (string.Equals(matchBy, "ma", StringComparison.OrdinalIgnoreCase) && !string.IsNullOrEmpty(targetMa))
                    {
                        for (int k = 0; k < hm.CViecs.Count; k++)
                        {
                            if (string.Equals(hm.CViecs[k].Ma, targetMa, StringComparison.OrdinalIgnoreCase)) { existing = hm.CViecs[k]; break; }
                        }
                    }

                    if (existing != null)
                    {
                        PopulateFromJObject(existing, itemObj, lookupFiles);
                        updated++;
                    }
                    else
                    {
                        CongViec cv = new CongViec();
                        cv.HSVL = 1.0;
                        cv.HSNC = 1.0;
                        cv.HSM = 1.0;
                        PopulateFromJObject(cv, itemObj, lookupFiles);
                        hm.CViecs.Add(cv);
                        added++;
                    }
                }
            }

            RecalcHangMuc(hm);
            SaveCongTrinh(path, ct, true);

            Dictionary<string, object> res = new Dictionary<string, object>();
            res["path"] = path;
            res["hang_muc"] = hm.Name;
            res["added"] = added;
            res["updated"] = updated;
            res["deleted"] = deleted;
            res["total_items"] = hm.CViecs.Count;
            res["total_direct"] = hm.ChiPhiXDBeforeTax;
            return res;
        }

        public static List<CongViec> LoadCongViecList(string path, string hangMucIndexOrName)
        {
            if (EtaEtaxService.IsEtaxPath(path))
            {
                Dictionary<string, object> boq = EtaEtaxService.GetEtaxBoq(path, hangMucIndexOrName, 0, 500);
                List<Dictionary<string, object>> rows = boq["items"] as List<Dictionary<string, object>>;
                List<CongViec> list = new List<CongViec>();
                if (rows != null)
                {
                    for (int i = 0; i < rows.Count; i++)
                    {
                        Dictionary<string, object> r = rows[i];
                        CongViec cv = new CongViec();
                        cv.STT = Convert.ToInt32(r["stt"]);
                        cv.Ma = Convert.ToString(r["ma"]);
                        cv.Ten = Convert.ToString(r["ten"]);
                        cv.DonVi = Convert.ToString(r["don_vi"]);
                        cv.KL = Convert.ToDouble(r["kl"]);
                        cv.DGVL = Convert.ToDouble(r["dg_vl"]);
                        cv.DGVLp = Convert.ToDouble(r["dg_vlp"]);
                        cv.DGNC = Convert.ToDouble(r["dg_nc"]);
                        cv.DGM = Convert.ToDouble(r["dg_m"]);
                        cv.TTVL = Convert.ToDouble(r["tt_vl"]);
                        cv.TTVLp = Convert.ToDouble(r["tt_vlp"]);
                        cv.TTNC = Convert.ToDouble(r["tt_nc"]);
                        cv.TTM = Convert.ToDouble(r["tt_m"]);
                        cv.HSVL = Convert.ToDouble(r["hs_vl"]);
                        cv.HSNC = Convert.ToDouble(r["hs_nc"]);
                        cv.HSM = Convert.ToDouble(r["hs_m"]);
                        list.Add(cv);
                    }
                }
                return list;
            }

            CongTrinh ct = LoadCongTrinh(path);
            HangMuc hm = FindHangMuc(ct, hangMucIndexOrName, true);
            if (hm == null) throw new ArgumentException("HangMuc not found: " + hangMucIndexOrName);
            return hm.CViecs ?? new List<CongViec>();
        }

        public static Dictionary<string, object> CalculateSummary(
            string path,
            string hangMucIndexOrName,
            string dgexPath,
            double tlGianTiepPct,
            double tlThuNhapPct,
            double vatPct)
        {
            double vl = 0, nc = 0, m = 0;
            List<CongViec> allCv = new List<CongViec>();
            int hmCount = 1;

            if (EtaEtaxService.IsEtaxPath(path))
            {
                Dictionary<string, object> openRes = EtaEtaxService.OpenEtax(path);
                hmCount = Convert.ToInt32(openRes["hang_muc_count"]);
                if (string.IsNullOrEmpty(hangMucIndexOrName))
                {
                    for (int h = 0; h < hmCount; h++)
                    {
                        allCv.AddRange(LoadCongViecList(path, h.ToString()));
                    }
                }
                else
                {
                    hmCount = 1;
                    allCv.AddRange(LoadCongViecList(path, hangMucIndexOrName));
                }
            }
            else
            {
                CongTrinh ct = LoadCongTrinh(path);
                List<HangMuc> targets = new List<HangMuc>();
                if (string.IsNullOrEmpty(hangMucIndexOrName))
                {
                    targets.AddRange(ct.HMuc);
                }
                else
                {
                    HangMuc hm = FindHangMuc(ct, hangMucIndexOrName, false);
                    if (hm == null) throw new ArgumentException("HangMuc not found: " + hangMucIndexOrName);
                    targets.Add(hm);
                }
                hmCount = targets.Count;
                for (int i = 0; i < targets.Count; i++)
                {
                    if (targets[i].CViecs != null) allCv.AddRange(targets[i].CViecs);
                }
            }

            for (int j = 0; j < allCv.Count; j++)
            {
                CongViec cv = allCv[j];
                vl += EtaDbService.ToDouble(cv.TTVL);
                nc += cv.TTNC;
                m += cv.TTM;
            }

            double t = vl + nc + m;
            double gt = t * (tlGianTiepPct / 100.0);
            double tl = (t + gt) * (tlThuNhapPct / 100.0);
            double gBeforeTax = t + gt + tl;
            double vat = gBeforeTax * (vatPct / 100.0);
            double gAfterTax = gBeforeTax + vat;

            Dictionary<string, object> summary = new Dictionary<string, object>();
            summary["chi_phi_vl"] = Math.Round(vl, 0);
            summary["chi_phi_nc"] = Math.Round(nc, 0);
            summary["chi_phi_m"] = Math.Round(m, 0);
            summary["chi_phi_truc_tiep_T"] = Math.Round(t, 0);
            summary["ty_le_gian_tiep_pct"] = tlGianTiepPct;
            summary["chi_phi_gian_tiep_GT"] = Math.Round(gt, 0);
            summary["ty_le_thu_nhap_pct"] = tlThuNhapPct;
            summary["thu_nhap_chiu_thue_TL"] = Math.Round(tl, 0);
            summary["chi_phi_xd_truoc_thue_G"] = Math.Round(gBeforeTax, 0);
            summary["vat_pct"] = vatPct;
            summary["thue_gtgt"] = Math.Round(vat, 0);
            summary["chi_phi_xd_sau_thue_Gxd"] = Math.Round(gAfterTax, 0);

            List<Dictionary<string, object>> thvt = null;
            if (!string.IsNullOrEmpty(dgexPath))
            {
                thvt = AggregateVatTu(allCv, dgexPath);
            }

            Dictionary<string, object> res = new Dictionary<string, object>();
            res["path"] = path;
            res["hang_muc_count"] = hmCount;
            res["work_item_count"] = allCv.Count;
            res["tong_hop_kinh_phi"] = summary;
            if (thvt != null)
            {
                res["tong_hop_vat_tu_count"] = thvt.Count;
                res["tong_hop_vat_tu"] = thvt;
            }
            return res;
        }

        public static List<Dictionary<string, object>> AggregateVatTu(List<CongViec> cvs, string dgexPathOrProvince)
        {
            List<string> files = EtaDbService.ResolveDgexFiles(dgexPathOrProvince, null);
            Dictionary<string, Dictionary<string, object>> agg = new Dictionary<string, Dictionary<string, object>>(StringComparer.OrdinalIgnoreCase);

            for (int i = 0; i < cvs.Count; i++)
            {
                CongViec cv = cvs[i];
                if (string.IsNullOrEmpty(cv.Ma) || cv.KL == 0) continue;

                string escMa = EtaDbService.EscSql(cv.Ma.Trim());
                for (int f = 0; f < files.Count; f++)
                {
                    DbExecute db = null;
                    bool foundInFile = false;
                    try
                    {
                        db = new DbExecute(files[f], true);
                        string sql = string.Format(
                            "SELECT hp.VatTuID, vt.Name, vt.Unit, vt.Loai, hp.DinhMuc, dg.GiaGoc " +
                            "FROM DMCongTacHaoPhi hp " +
                            "LEFT JOIN DMVatTu vt ON hp.VatTuID = vt.ID " +
                            "LEFT JOIN DGVatTu dg ON hp.VatTuID = dg.VatTuID " +
                            "WHERE hp.CongTacID = '{0}'",
                            escMa);
                        DataTable dt = db.Select(sql);
                        if (dt != null && dt.Rows.Count > 0)
                        {
                            foundInFile = true;
                            for (int r = 0; r < dt.Rows.Count; r++)
                            {
                                DataRow row = dt.Rows[r];
                                string vtId = EtaDbService.ToStr(row["VatTuID"]);
                                double qty = cv.KL * EtaDbService.ToDouble(row["DinhMuc"]);
                                double giaGoc = EtaDbService.ToDouble(row["GiaGoc"]);

                                if (!agg.ContainsKey(vtId))
                                {
                                    Dictionary<string, object> entry = new Dictionary<string, object>();
                                    entry["vat_tu_id"] = vtId;
                                    entry["name"] = EtaDbService.ToStr(row["Name"]);
                                    entry["unit"] = EtaDbService.ToStr(row["Unit"]);
                                    entry["loai"] = EtaDbService.ToStr(row["Loai"]);
                                    entry["tong_kl"] = qty;
                                    entry["gia_goc"] = giaGoc;
                                    entry["thanh_tien"] = qty * giaGoc;
                                    agg[vtId] = entry;
                                }
                                else
                                {
                                    Dictionary<string, object> entry = agg[vtId];
                                    double newQty = Convert.ToDouble(entry["tong_kl"]) + qty;
                                    entry["tong_kl"] = newQty;
                                    entry["thanh_tien"] = newQty * Convert.ToDouble(entry["gia_goc"]);
                                }
                            }
                        }
                    }
                    finally
                    {
                        if (db != null) { try { db.close(); } catch { } }
                    }
                    if (foundInFile) break;
                }
            }

            List<Dictionary<string, object>> list = new List<Dictionary<string, object>>(agg.Values);
            for (int i = 0; i < list.Count; i++)
            {
                list[i]["tong_kl"] = Math.Round(Convert.ToDouble(list[i]["tong_kl"]), 4);
                list[i]["thanh_tien"] = Math.Round(Convert.ToDouble(list[i]["thanh_tien"]), 0);
            }
            return list;
        }
    }
}
