using System;
using System.Collections.Generic;
using System.Data;
using System.Diagnostics;
using System.IO;
using System.Text.RegularExpressions;
using ETAIO;

namespace EtaMcp
{
    public static class EtaDbService
    {
        private static readonly Dictionary<string, Dictionary<string, object>> _metaCache =
            new Dictionary<string, Dictionary<string, object>>(StringComparer.OrdinalIgnoreCase);

        public static string GetEtaRoot()
        {
            string env = Environment.GetEnvironmentVariable("ETA_ROOT");
            if (!string.IsNullOrEmpty(env))
            {
                return env.TrimEnd('\\', '/');
            }
            return @"C:\DuToanEta";
        }

        public static string GetEtaExeDir()
        {
            return Path.Combine(GetEtaRoot(), "ETA");
        }

        public static string GetTinhTpDir()
        {
            return Path.Combine(GetEtaRoot(), @"Data\TinhTP");
        }

        public static string GetTdvtPath()
        {
            return Path.Combine(GetTinhTpDir(), "TDVT.dgex");
        }

        public static string EscSql(string s)
        {
            if (s == null) return "";
            return s.Replace("'", "''");
        }

        public static double ToDouble(object val)
        {
            if (val == null || val == DBNull.Value) return 0.0;
            double d;
            if (double.TryParse(Convert.ToString(val), out d)) return d;
            return 0.0;
        }

        public static string ToStr(object val)
        {
            if (val == null || val == DBNull.Value) return "";
            return Convert.ToString(val);
        }

        public static Dictionary<string, object> Health()
        {
            string root = GetEtaRoot();
            string etaDir = GetEtaExeDir();
            string tinhDir = GetTinhTpDir();
            string tdvtPath = GetTdvtPath();

            bool rootOk = Directory.Exists(root);
            bool etaOk = Directory.Exists(etaDir) && File.Exists(Path.Combine(etaDir, "DuToanEta.exe"));
            bool tinhOk = Directory.Exists(tinhDir);

            int provinceCount = 0;
            int dgexCount = 0;
            if (tinhOk)
            {
                string[] dirs = Directory.GetDirectories(tinhDir);
                for (int i = 0; i < dirs.Length; i++)
                {
                    string name = Path.GetFileName(dirs[i]);
                    if (!string.Equals(name, "BackUp", StringComparison.OrdinalIgnoreCase))
                    {
                        provinceCount++;
                    }
                }
                dgexCount = Directory.GetFiles(tinhDir, "*.dgex", SearchOption.AllDirectories).Length;
            }

            bool tdvtOk = false;
            string tdvtErr = null;
            if (File.Exists(tdvtPath))
            {
                DbExecute db = null;
                try
                {
                    db = new DbExecute(tdvtPath, true);
                    object cnt = db.executeScalar("SELECT COUNT(*) FROM DMVatTu");
                    if (cnt != null) tdvtOk = true;
                }
                catch (Exception ex)
                {
                    tdvtErr = ex.Message;
                }
                finally
                {
                    if (db != null)
                    {
                        try { db.close(); } catch { }
                    }
                }
            }
            else
            {
                tdvtErr = "TDVT.dgex not found";
            }

            List<Dictionary<string, object>> procs = new List<Dictionary<string, object>>();
            Process[] running = Process.GetProcessesByName("DuToanEta");
            for (int i = 0; i < running.Length; i++)
            {
                Dictionary<string, object> p = new Dictionary<string, object>();
                p["pid"] = running[i].Id;
                p["title"] = running[i].MainWindowTitle;
                procs.Add(p);
            }

            Dictionary<string, object> res = new Dictionary<string, object>();
            res["ok"] = rootOk && etaOk && tinhOk && tdvtOk;
            res["eta_root"] = root;
            res["eta_exe_exists"] = etaOk;
            res["tinh_tp_exists"] = tinhOk;
            res["province_count"] = provinceCount;
            res["dgex_count"] = dgexCount;
            res["tdvt_ok"] = tdvtOk;
            if (tdvtErr != null) res["tdvt_error"] = tdvtErr;
            res["running_dutoan_eta"] = procs;
            return res;
        }

        private static Dictionary<string, object> ReadDgexMeta(string dgexPath)
        {
            if (_metaCache.ContainsKey(dgexPath))
            {
                return _metaCache[dgexPath];
            }

            Dictionary<string, object> info = new Dictionary<string, object>();
            info["file"] = Path.GetFileName(dgexPath);
            info["path"] = dgexPath;

            DbExecute db = null;
            try
            {
                db = new DbExecute(dgexPath, true);
                DataTable dt = db.Select("SELECT ID, TenDonGia, QuyetDinh, DinhMuc, Loai FROM ThongTinChung LIMIT 1");
                if (dt != null && dt.Rows.Count > 0)
                {
                    DataRow r = dt.Rows[0];
                    info["id"] = ToStr(r["ID"]);
                    info["ten_don_gia"] = ToStr(r["TenDonGia"]);
                    info["quyet_dinh"] = ToStr(r["QuyetDinh"]);
                    info["dinh_muc"] = ToStr(r["DinhMuc"]);
                    info["loai"] = ToStr(r["Loai"]);
                }
            }
            catch (Exception ex)
            {
                info["error"] = ex.Message;
            }
            finally
            {
                if (db != null)
                {
                    try { db.close(); } catch { }
                }
            }

            _metaCache[dgexPath] = info;
            return info;
        }

        public static Dictionary<string, object> ListProvinces(string filter, bool includeFiles)
        {
            string tinhDir = GetTinhTpDir();
            if (!Directory.Exists(tinhDir))
            {
                throw new DirectoryNotFoundException("TinhTP directory not found: " + tinhDir);
            }

            string[] dirs = Directory.GetDirectories(tinhDir);
            Array.Sort(dirs, StringComparer.OrdinalIgnoreCase);

            List<Dictionary<string, object>> provinces = new List<Dictionary<string, object>>();
            for (int i = 0; i < dirs.Length; i++)
            {
                string provName = Path.GetFileName(dirs[i]);
                if (string.Equals(provName, "BackUp", StringComparison.OrdinalIgnoreCase)) continue;
                if (!string.IsNullOrEmpty(filter) &&
                    provName.IndexOf(filter, StringComparison.OrdinalIgnoreCase) < 0)
                {
                    continue;
                }

                string[] dgexFiles = Directory.GetFiles(dirs[i], "*.dgex", SearchOption.AllDirectories);
                Array.Sort(dgexFiles, StringComparer.OrdinalIgnoreCase);

                Dictionary<string, object> provObj = new Dictionary<string, object>();
                provObj["province"] = provName;
                provObj["dgex_count"] = dgexFiles.Length;

                if (includeFiles)
                {
                    List<Dictionary<string, object>> fileList = new List<Dictionary<string, object>>();
                    for (int j = 0; j < dgexFiles.Length; j++)
                    {
                        fileList.Add(ReadDgexMeta(dgexFiles[j]));
                    }
                    provObj["files"] = fileList;
                }
                provinces.Add(provObj);
            }

            Dictionary<string, object> res = new Dictionary<string, object>();
            res["tinh_tp_dir"] = tinhDir;
            res["count"] = provinces.Count;
            res["provinces"] = provinces;
            return res;
        }

        public static List<string> ResolveDgexFiles(string dgexPathOrProvince, string fileFilter)
        {
            List<string> results = new List<string>();
            if (string.IsNullOrEmpty(dgexPathOrProvince))
            {
                string tdvt = GetTdvtPath();
                if (File.Exists(tdvt)) results.Add(tdvt);
                return results;
            }

            if (File.Exists(dgexPathOrProvince))
            {
                results.Add(dgexPathOrProvince);
                return results;
            }

            string tinhDir = GetTinhTpDir();
            string candidateDir = Path.Combine(tinhDir, dgexPathOrProvince);
            if (!Directory.Exists(candidateDir))
            {
                // Partial match on province folder name
                string[] dirs = Directory.GetDirectories(tinhDir);
                for (int i = 0; i < dirs.Length; i++)
                {
                    string name = Path.GetFileName(dirs[i]);
                    if (name.IndexOf(dgexPathOrProvince, StringComparison.OrdinalIgnoreCase) >= 0)
                    {
                        candidateDir = dirs[i];
                        break;
                    }
                }
            }

            if (Directory.Exists(candidateDir))
            {
                string[] files = Directory.GetFiles(candidateDir, "*.dgex", SearchOption.AllDirectories);
                Array.Sort(files, StringComparer.OrdinalIgnoreCase);
                for (int i = 0; i < files.Length; i++)
                {
                    if (!string.IsNullOrEmpty(fileFilter) &&
                        Path.GetFileName(files[i]).IndexOf(fileFilter, StringComparison.OrdinalIgnoreCase) < 0)
                    {
                        continue;
                    }
                    results.Add(files[i]);
                }
            }

            if (results.Count == 0)
            {
                throw new FileNotFoundException("Cannot resolve .dgex file or province: " + dgexPathOrProvince);
            }
            return results;
        }

        public static Dictionary<string, object> SearchDinhMuc(
            string dgexPathOrProvince,
            string fileFilter,
            string code,
            string keyword,
            int limit)
        {
            if (limit <= 0) limit = 25;
            if (limit > 200) limit = 200;

            List<string> files = ResolveDgexFiles(dgexPathOrProvince, fileFilter);
            List<Dictionary<string, object>> items = new List<Dictionary<string, object>>();

            List<string> conditions = new List<string>();
            if (!string.IsNullOrEmpty(code))
            {
                conditions.Add("m.ID LIKE '%" + EscSql(code.Trim()) + "%'");
            }
            if (!string.IsNullOrEmpty(keyword))
            {
                string kw = EscSql(keyword.Trim());
                conditions.Add("(m.Name LIKE '%" + kw + "%' OR m.NameS LIKE '%" + kw + "%')");
            }
            string whereClause = conditions.Count > 0 ? ("WHERE " + string.Join(" AND ", conditions.ToArray())) : "";

            for (int f = 0; f < files.Count && items.Count < limit; f++)
            {
                string dgexPath = files[f];
                int remaining = limit - items.Count;
                DbExecute db = null;
                try
                {
                    db = new DbExecute(dgexPath, true);
                    string sql = string.Format(
                        "SELECT m.ID, m.Name, m.Unit, d.GiaVatLieu, d.GiaVatLieuP, d.GiaNhanCong, d.GiaMay, d.Notes " +
                        "FROM DMCongTac m LEFT JOIN DGCongTac d ON m.ID = d.CongTacID {0} LIMIT {1}",
                        whereClause, remaining);
                    DataTable dt = db.Select(sql);
                    if (dt != null)
                    {
                        for (int r = 0; r < dt.Rows.Count; r++)
                        {
                            DataRow row = dt.Rows[r];
                            Dictionary<string, object> obj = new Dictionary<string, object>();
                            obj["id"] = ToStr(row["ID"]);
                            obj["name"] = ToStr(row["Name"]);
                            obj["unit"] = ToStr(row["Unit"]);
                            obj["gia_vl"] = ToDouble(row["GiaVatLieu"]);
                            obj["gia_vlp"] = ToDouble(row["GiaVatLieuP"]);
                            obj["gia_nc"] = ToDouble(row["GiaNhanCong"]);
                            obj["gia_m"] = ToDouble(row["GiaMay"]);
                            obj["notes"] = ToStr(row["Notes"]);
                            obj["source_file"] = dgexPath;
                            items.Add(obj);
                        }
                    }
                }
                finally
                {
                    if (db != null)
                    {
                        try { db.close(); } catch { }
                    }
                }
            }

            Dictionary<string, object> res = new Dictionary<string, object>();
            res["count"] = items.Count;
            res["searched_files"] = files.Count;
            res["items"] = items;
            return res;
        }

        public static Dictionary<string, object> LookupSingleCongTac(List<string> dgexFiles, string congTacId)
        {
            if (string.IsNullOrEmpty(congTacId) || dgexFiles == null || dgexFiles.Count == 0) return null;
            string escId = EscSql(congTacId.Trim());

            for (int f = 0; f < dgexFiles.Count; f++)
            {
                DbExecute db = null;
                try
                {
                    db = new DbExecute(dgexFiles[f], true);
                    string sql = string.Format(
                        "SELECT m.ID, m.Name, m.Unit, d.GiaVatLieu, d.GiaVatLieuP, d.GiaNhanCong, d.GiaMay, d.Notes " +
                        "FROM DMCongTac m LEFT JOIN DGCongTac d ON m.ID = d.CongTacID WHERE m.ID = '{0}' LIMIT 1",
                        escId);
                    DataTable dt = db.Select(sql);
                    if (dt != null && dt.Rows.Count > 0)
                    {
                        DataRow row = dt.Rows[0];
                        Dictionary<string, object> obj = new Dictionary<string, object>();
                        obj["id"] = ToStr(row["ID"]);
                        obj["name"] = ToStr(row["Name"]);
                        obj["unit"] = ToStr(row["Unit"]);
                        obj["gia_vl"] = ToDouble(row["GiaVatLieu"]);
                        obj["gia_vlp"] = ToDouble(row["GiaVatLieuP"]);
                        obj["gia_nc"] = ToDouble(row["GiaNhanCong"]);
                        obj["gia_m"] = ToDouble(row["GiaMay"]);
                        obj["notes"] = ToStr(row["Notes"]);
                        obj["source_file"] = dgexFiles[f];
                        return obj;
                    }
                }
                finally
                {
                    if (db != null)
                    {
                        try { db.close(); } catch { }
                    }
                }
            }
            return null;
        }

        public static Dictionary<string, object> GetHaoPhi(
            string dgexPathOrProvince,
            string fileFilter,
            string congTacId,
            bool includeSubMix)
        {
            if (string.IsNullOrEmpty(congTacId))
            {
                throw new ArgumentException("cong_tac_id is required");
            }

            List<string> files = ResolveDgexFiles(dgexPathOrProvince, fileFilter);
            string escId = EscSql(congTacId.Trim());

            Dictionary<string, object> workInfo = null;
            List<Dictionary<string, object>> haoPhiList = new List<Dictionary<string, object>>();
            string matchedFile = null;

            for (int f = 0; f < files.Count; f++)
            {
                DbExecute db = null;
                try
                {
                    db = new DbExecute(files[f], true);
                    string sqlInfo = string.Format(
                        "SELECT m.ID, m.Name, m.Unit, d.GiaVatLieu, d.GiaVatLieuP, d.GiaNhanCong, d.GiaMay " +
                        "FROM DMCongTac m LEFT JOIN DGCongTac d ON m.ID = d.CongTacID WHERE m.ID = '{0}' LIMIT 1",
                        escId);
                    DataTable dtInfo = db.Select(sqlInfo);

                    string sqlHp = string.Format(
                        "SELECT hp.VatTuID, vt.Name, vt.Unit, vt.Loai, hp.DinhMuc, hp.Loai AS HpLoai, dg.GiaGoc " +
                        "FROM DMCongTacHaoPhi hp " +
                        "LEFT JOIN DMVatTu vt ON hp.VatTuID = vt.ID " +
                        "LEFT JOIN DGVatTu dg ON hp.VatTuID = dg.VatTuID " +
                        "WHERE hp.CongTacID = '{0}'",
                        escId);
                    DataTable dtHp = db.Select(sqlHp);

                    if ((dtInfo != null && dtInfo.Rows.Count > 0) || (dtHp != null && dtHp.Rows.Count > 0))
                    {
                        matchedFile = files[f];
                        if (dtInfo != null && dtInfo.Rows.Count > 0)
                        {
                            DataRow r = dtInfo.Rows[0];
                            workInfo = new Dictionary<string, object>();
                            workInfo["id"] = ToStr(r["ID"]);
                            workInfo["name"] = ToStr(r["Name"]);
                            workInfo["unit"] = ToStr(r["Unit"]);
                            workInfo["gia_vl"] = ToDouble(r["GiaVatLieu"]);
                            workInfo["gia_vlp"] = ToDouble(r["GiaVatLieuP"]);
                            workInfo["gia_nc"] = ToDouble(r["GiaNhanCong"]);
                            workInfo["gia_m"] = ToDouble(r["GiaMay"]);
                        }

                        if (dtHp != null)
                        {
                            for (int i = 0; i < dtHp.Rows.Count; i++)
                            {
                                DataRow hr = dtHp.Rows[i];
                                string vtId = ToStr(hr["VatTuID"]);
                                Dictionary<string, object> hpObj = new Dictionary<string, object>();
                                hpObj["vat_tu_id"] = vtId;
                                hpObj["name"] = ToStr(hr["Name"]);
                                hpObj["unit"] = ToStr(hr["Unit"]);
                                hpObj["loai"] = ToStr(hr["Loai"]);
                                hpObj["dinh_muc"] = ToDouble(hr["DinhMuc"]);
                                hpObj["gia_goc"] = ToDouble(hr["GiaGoc"]);

                                if (includeSubMix && !string.IsNullOrEmpty(vtId))
                                {
                                    List<Dictionary<string, object>> subMix = QuerySubMix(db, vtId);
                                    if (subMix.Count == 0 && File.Exists(GetTdvtPath()))
                                    {
                                        DbExecute tdvtDb = null;
                                        try
                                        {
                                            tdvtDb = new DbExecute(GetTdvtPath(), true);
                                            subMix = QuerySubMix(tdvtDb, vtId);
                                        }
                                        finally
                                        {
                                            if (tdvtDb != null) { try { tdvtDb.close(); } catch { } }
                                        }
                                    }
                                    if (subMix.Count > 0)
                                    {
                                        hpObj["sub_mix"] = subMix;
                                    }
                                }
                                haoPhiList.Add(hpObj);
                            }
                        }
                        break;
                    }
                }
                finally
                {
                    if (db != null)
                    {
                        try { db.close(); } catch { }
                    }
                }
            }

            Dictionary<string, object> res = new Dictionary<string, object>();
            res["cong_tac_id"] = congTacId;
            res["source_file"] = matchedFile;
            res["work_info"] = workInfo;
            res["hao_phi_count"] = haoPhiList.Count;
            res["hao_phi"] = haoPhiList;
            return res;
        }

        private static List<Dictionary<string, object>> QuerySubMix(DbExecute db, string vatTuId)
        {
            List<Dictionary<string, object>> list = new List<Dictionary<string, object>>();
            string sql = string.Format(
                "SELECT s.VatTuIDSub, vt.Name, vt.Unit, vt.Loai, s.DinhMuc, dg.GiaGoc " +
                "FROM DMVatTuHaoPhi s " +
                "LEFT JOIN DMVatTu vt ON s.VatTuIDSub = vt.ID " +
                "LEFT JOIN DGVatTu dg ON s.VatTuIDSub = dg.VatTuID " +
                "WHERE s.VatTuID = '{0}'",
                EscSql(vatTuId));
            DataTable dt = db.Select(sql);
            if (dt != null)
            {
                for (int i = 0; i < dt.Rows.Count; i++)
                {
                    DataRow r = dt.Rows[i];
                    Dictionary<string, object> obj = new Dictionary<string, object>();
                    obj["vat_tu_id"] = ToStr(r["VatTuIDSub"]);
                    obj["name"] = ToStr(r["Name"]);
                    obj["unit"] = ToStr(r["Unit"]);
                    obj["loai"] = ToStr(r["Loai"]);
                    obj["dinh_muc"] = ToDouble(r["DinhMuc"]);
                    obj["gia_goc"] = ToDouble(r["GiaGoc"]);
                    list.Add(obj);
                }
            }
            return list;
        }

        public static Dictionary<string, object> SearchVatTu(
            string dgexPathOrProvince,
            string fileFilter,
            string code,
            string keyword,
            string loai,
            int limit)
        {
            if (limit <= 0) limit = 30;
            if (limit > 200) limit = 200;

            List<string> files = ResolveDgexFiles(dgexPathOrProvince, fileFilter);
            List<Dictionary<string, object>> items = new List<Dictionary<string, object>>();

            List<string> conds = new List<string>();
            if (!string.IsNullOrEmpty(code))
            {
                conds.Add("v.ID LIKE '%" + EscSql(code.Trim()) + "%'");
            }
            if (!string.IsNullOrEmpty(keyword))
            {
                conds.Add("v.Name LIKE '%" + EscSql(keyword.Trim()) + "%'");
            }
            if (!string.IsNullOrEmpty(loai))
            {
                conds.Add("v.Loai = '" + EscSql(loai.Trim()) + "'");
            }
            string whereClause = conds.Count > 0 ? ("WHERE " + string.Join(" AND ", conds.ToArray())) : "";

            for (int f = 0; f < files.Count && items.Count < limit; f++)
            {
                int remaining = limit - items.Count;
                DbExecute db = null;
                try
                {
                    db = new DbExecute(files[f], true);
                    string sql = string.Format(
                        "SELECT v.ID, v.Name, v.Unit, v.Loai, v.TyTrong, dg.GiaGoc " +
                        "FROM DMVatTu v LEFT JOIN DGVatTu dg ON v.ID = dg.VatTuID {0} LIMIT {1}",
                        whereClause, remaining);
                    DataTable dt = db.Select(sql);
                    if (dt != null)
                    {
                        for (int i = 0; i < dt.Rows.Count; i++)
                        {
                            DataRow r = dt.Rows[i];
                            Dictionary<string, object> obj = new Dictionary<string, object>();
                            obj["id"] = ToStr(r["ID"]);
                            obj["name"] = ToStr(r["Name"]);
                            obj["unit"] = ToStr(r["Unit"]);
                            obj["loai"] = ToStr(r["Loai"]);
                            obj["ty_trong"] = ToDouble(r["TyTrong"]);
                            obj["gia_goc"] = ToDouble(r["GiaGoc"]);
                            obj["source_file"] = files[f];
                            items.Add(obj);
                        }
                    }
                }
                finally
                {
                    if (db != null) { try { db.close(); } catch { } }
                }
            }

            Dictionary<string, object> res = new Dictionary<string, object>();
            res["count"] = items.Count;
            res["items"] = items;
            return res;
        }

        public static Dictionary<string, object> QueryDb(string dgexPath, string sql, int maxRows)
        {
            if (string.IsNullOrEmpty(dgexPath) || !File.Exists(dgexPath))
            {
                throw new FileNotFoundException("dgex file not found: " + dgexPath);
            }
            if (string.IsNullOrEmpty(sql))
            {
                throw new ArgumentException("sql is required");
            }
            if (maxRows <= 0) maxRows = 100;
            if (maxRows > 500) maxRows = 500;

            string trimmed = sql.Trim();
            if (!Regex.IsMatch(trimmed, @"^(SELECT|PRAGMA)\b", RegexOptions.IgnoreCase))
            {
                throw new InvalidOperationException("Only read-only SELECT or PRAGMA queries are allowed.");
            }
            if (Regex.IsMatch(trimmed, @"\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|REPLACE|ATTACH|DETACH|VACUUM|REINDEX)\b", RegexOptions.IgnoreCase))
            {
                throw new InvalidOperationException("Mutating SQL keywords are forbidden.");
            }

            DbExecute db = null;
            try
            {
                db = new DbExecute(dgexPath, true);
                DataTable dt = db.Select(trimmed);
                List<string> cols = new List<string>();
                List<Dictionary<string, object>> rows = new List<Dictionary<string, object>>();

                if (dt != null)
                {
                    for (int c = 0; c < dt.Columns.Count; c++)
                    {
                        cols.Add(dt.Columns[c].ColumnName);
                    }
                    int count = Math.Min(dt.Rows.Count, maxRows);
                    for (int r = 0; r < count; r++)
                    {
                        Dictionary<string, object> rowObj = new Dictionary<string, object>();
                        for (int c = 0; c < dt.Columns.Count; c++)
                        {
                            object val = dt.Rows[r][c];
                            rowObj[cols[c]] = (val == DBNull.Value) ? null : val;
                        }
                        rows.Add(rowObj);
                    }
                }

                Dictionary<string, object> res = new Dictionary<string, object>();
                res["columns"] = cols;
                res["total_rows"] = (dt != null) ? dt.Rows.Count : 0;
                res["returned_rows"] = rows.Count;
                res["rows"] = rows;
                return res;
            }
            finally
            {
                if (db != null) { try { db.close(); } catch { } }
            }
        }
    }
}
