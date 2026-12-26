using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using DocumentFormat.OpenXml;
using DocumentFormat.OpenXml.Packaging;
using DocumentFormat.OpenXml.Spreadsheet;
using ETADat;
using Newtonsoft.Json.Linq;

namespace EtaMcp
{
    public static class EtaExcelService
    {
        private static string ColName(int colIndex1Based)
        {
            string name = "";
            int n = colIndex1Based;
            while (n > 0)
            {
                int rem = (n - 1) % 26;
                name = (char)('A' + rem) + name;
                n = (n - 1) / 26;
            }
            return name;
        }

        private static Cell TextCell(string col, int row, string text)
        {
            Cell c = new Cell();
            c.CellReference = col + row.ToString(CultureInfo.InvariantCulture);
            c.DataType = CellValues.String;
            c.CellValue = new CellValue(text ?? "");
            return c;
        }

        private static Cell NumCell(string col, int row, double val)
        {
            Cell c = new Cell();
            c.CellReference = col + row.ToString(CultureInfo.InvariantCulture);
            c.DataType = CellValues.Number;
            c.CellValue = new CellValue(val.ToString(CultureInfo.InvariantCulture));
            return c;
        }

        private static Cell FormulaCell(string col, int row, string formula, double cachedVal)
        {
            Cell c = new Cell();
            c.CellReference = col + row.ToString(CultureInfo.InvariantCulture);
            c.CellFormula = new CellFormula(formula);
            c.CellValue = new CellValue(cachedVal.ToString(CultureInfo.InvariantCulture));
            return c;
        }

        private static Row MakeHeaderRow(int rowNum, string[] headers)
        {
            Row r = new Row();
            r.RowIndex = (uint)rowNum;
            for (int i = 0; i < headers.Length; i++)
            {
                r.Append(TextCell(ColName(i + 1), rowNum, headers[i]));
            }
            return r;
        }

        public static Dictionary<string, object> ExportExcel(
            string etaPath,
            string xlsxPath,
            string hangMucIndexOrName,
            string dgexPath)
        {
            if (string.IsNullOrEmpty(xlsxPath)) throw new ArgumentException("xlsx_path is required");

            string dir = Path.GetDirectoryName(xlsxPath);
            if (!string.IsNullOrEmpty(dir) && !Directory.Exists(dir))
            {
                Directory.CreateDirectory(dir);
            }

            List<CongViec> cvs = EtaProjectService.LoadCongViecList(etaPath, hangMucIndexOrName);
            Dictionary<string, object> summaryRes = EtaProjectService.CalculateSummary(
                etaPath, hangMucIndexOrName, dgexPath, 7.3, 5.5, 8.0);
            Dictionary<string, object> thkp = summaryRes["tong_hop_kinh_phi"] as Dictionary<string, object>;
            List<Dictionary<string, object>> thvt = summaryRes.ContainsKey("tong_hop_vat_tu")
                ? (summaryRes["tong_hop_vat_tu"] as List<Dictionary<string, object>>)
                : null;

            using (SpreadsheetDocument doc = SpreadsheetDocument.Create(xlsxPath, SpreadsheetDocumentType.Workbook))
            {
                WorkbookPart wbPart = doc.AddWorkbookPart();
                wbPart.Workbook = new Workbook();
                Sheets sheets = wbPart.Workbook.AppendChild(new Sheets());
                uint sheetId = 1;

                // Sheet 1: TienLuong
                WorksheetPart ws1 = wbPart.AddNewPart<WorksheetPart>();
                SheetData sd1 = new SheetData();
                ws1.Worksheet = new Worksheet(sd1);
                sheets.Append(new Sheet { Id = wbPart.GetIdOfPart(ws1), SheetId = sheetId++, Name = "TienLuong" });

                sd1.Append(MakeHeaderRow(1, new string[] {
                    "STT", "Mã hiệu", "Tên công tác", "Đơn vị", "Khối lượng",
                    "ĐG Vật liệu", "ĐG Nhân công", "ĐG Máy",
                    "TT Vật liệu", "TT Nhân công", "TT Máy"
                }));

                for (int i = 0; i < cvs.Count; i++)
                {
                    CongViec cv = cvs[i];
                    int rNum = i + 2;
                    Row row = new Row { RowIndex = (uint)rNum };
                    row.Append(NumCell("A", rNum, cv.STT > 0 ? cv.STT : (i + 1)));
                    row.Append(TextCell("B", rNum, cv.Ma));
                    row.Append(TextCell("C", rNum, cv.Ten));
                    row.Append(TextCell("D", rNum, cv.DonVi));
                    row.Append(NumCell("E", rNum, cv.KL));
                    row.Append(NumCell("F", rNum, cv.DGVL));
                    row.Append(NumCell("G", rNum, cv.DGNC));
                    row.Append(NumCell("H", rNum, cv.DGM));
                    row.Append(FormulaCell("I", rNum, string.Format("E{0}*F{0}", rNum), EtaDbService.ToDouble(cv.TTVL)));
                    row.Append(FormulaCell("J", rNum, string.Format("E{0}*G{0}", rNum), cv.TTNC));
                    row.Append(FormulaCell("K", rNum, string.Format("E{0}*H{0}", rNum), cv.TTM));
                    sd1.Append(row);
                }

                int totalRow = cvs.Count + 2;
                Row tRow = new Row { RowIndex = (uint)totalRow };
                tRow.Append(TextCell("C", totalRow, "TỔNG CỘNG TRỰC TIẾP"));
                if (cvs.Count > 0)
                {
                    tRow.Append(FormulaCell("I", totalRow, string.Format("SUM(I2:I{0})", totalRow - 1), Convert.ToDouble(thkp["chi_phi_vl"])));
                    tRow.Append(FormulaCell("J", totalRow, string.Format("SUM(J2:J{0})", totalRow - 1), Convert.ToDouble(thkp["chi_phi_nc"])));
                    tRow.Append(FormulaCell("K", totalRow, string.Format("SUM(K2:K{0})", totalRow - 1), Convert.ToDouble(thkp["chi_phi_m"])));
                }
                sd1.Append(tRow);

                // Sheet 2: TongHopKinhPhi
                WorksheetPart ws2 = wbPart.AddNewPart<WorksheetPart>();
                SheetData sd2 = new SheetData();
                ws2.Worksheet = new Worksheet(sd2);
                sheets.Append(new Sheet { Id = wbPart.GetIdOfPart(ws2), SheetId = sheetId++, Name = "TongHopKinhPhi" });

                sd2.Append(MakeHeaderRow(1, new string[] { "Khoản mục chi phí", "Ký hiệu", "Giá trị (VNĐ)" }));
                string[,] kpRows = new string[,] {
                    { "Chi phí vật liệu", "VL", Convert.ToString(thkp["chi_phi_vl"]) },
                    { "Chi phí nhân công", "NC", Convert.ToString(thkp["chi_phi_nc"]) },
                    { "Chi phí máy thi công", "M", Convert.ToString(thkp["chi_phi_m"]) },
                    { "Chi phí trực tiếp", "T", Convert.ToString(thkp["chi_phi_truc_tiep_T"]) },
                    { "Chi phí gián tiếp", "GT", Convert.ToString(thkp["chi_phi_gian_tiep_GT"]) },
                    { "Thu nhập chịu thuế tính trước", "TL", Convert.ToString(thkp["thu_nhap_chiu_thue_TL"]) },
                    { "Chi phí xây dựng trước thuế", "G", Convert.ToString(thkp["chi_phi_xd_truoc_thue_G"]) },
                    { "Thuế GTGT", "VAT", Convert.ToString(thkp["thue_gtgt"]) },
                    { "Chi phí xây dựng sau thuế", "Gxd", Convert.ToString(thkp["chi_phi_xd_sau_thue_Gxd"]) }
                };
                for (int r = 0; r < kpRows.GetLength(0); r++)
                {
                    int rn = r + 2;
                    Row row = new Row { RowIndex = (uint)rn };
                    row.Append(TextCell("A", rn, kpRows[r, 0]));
                    row.Append(TextCell("B", rn, kpRows[r, 1]));
                    row.Append(NumCell("C", rn, EtaDbService.ToDouble(kpRows[r, 2])));
                    sd2.Append(row);
                }

                // Sheet 3: TongHopVatTu (optional)
                if (thvt != null && thvt.Count > 0)
                {
                    WorksheetPart ws3 = wbPart.AddNewPart<WorksheetPart>();
                    SheetData sd3 = new SheetData();
                    ws3.Worksheet = new Worksheet(sd3);
                    sheets.Append(new Sheet { Id = wbPart.GetIdOfPart(ws3), SheetId = sheetId++, Name = "TongHopVatTu" });
                    sd3.Append(MakeHeaderRow(1, new string[] { "Mã VT", "Tên vật tư", "Đơn vị", "Loại", "Tổng KL", "Giá gốc", "Thành tiền" }));

                    for (int i = 0; i < thvt.Count; i++)
                    {
                        int rn = i + 2;
                        Dictionary<string, object> vt = thvt[i];
                        Row row = new Row { RowIndex = (uint)rn };
                        row.Append(TextCell("A", rn, Convert.ToString(vt["vat_tu_id"])));
                        row.Append(TextCell("B", rn, Convert.ToString(vt["name"])));
                        row.Append(TextCell("C", rn, Convert.ToString(vt["unit"])));
                        row.Append(TextCell("D", rn, Convert.ToString(vt["loai"])));
                        row.Append(NumCell("E", rn, Convert.ToDouble(vt["tong_kl"])));
                        row.Append(NumCell("F", rn, Convert.ToDouble(vt["gia_goc"])));
                        row.Append(FormulaCell("G", rn, string.Format("E{0}*F{0}", rn), Convert.ToDouble(vt["thanh_tien"])));
                        sd3.Append(row);
                    }
                }

                wbPart.Workbook.Save();
            }

            Dictionary<string, object> res = new Dictionary<string, object>();
            res["ok"] = true;
            res["eta_path"] = etaPath;
            res["xlsx_path"] = xlsxPath;
            res["exported_items"] = cvs.Count;
            res["has_tong_hop_vat_tu"] = (thvt != null && thvt.Count > 0);
            return res;
        }

        private static string GetCellText(Cell cell, SharedStringTablePart sst)
        {
            if (cell == null) return "";
            string val = cell.CellValue != null ? cell.CellValue.Text : (cell.InnerText ?? "");
            if (cell.DataType != null && cell.DataType.Value == CellValues.SharedString && sst != null && sst.SharedStringTable != null)
            {
                int idx;
                if (int.TryParse(val, out idx))
                {
                    OpenXmlElement el = sst.SharedStringTable.ElementAtOrDefault(idx);
                    if (el != null) return el.InnerText;
                }
            }
            return val;
        }

        private static int GetColIndex(string cellRef)
        {
            if (string.IsNullOrEmpty(cellRef)) return 0;
            int col = 0;
            for (int i = 0; i < cellRef.Length; i++)
            {
                char ch = char.ToUpperInvariant(cellRef[i]);
                if (ch >= 'A' && ch <= 'Z')
                {
                    col = col * 26 + (ch - 'A' + 1);
                }
                else
                {
                    break;
                }
            }
            return col - 1;
        }

        public static Dictionary<string, object> ImportExcel(
            string xlsxPath,
            string etaPath,
            string sheetName,
            string projectName,
            string tinhTp,
            string hangMucName,
            string dgexPath,
            bool overwrite)
        {
            if (string.IsNullOrEmpty(xlsxPath) || !File.Exists(xlsxPath))
            {
                throw new FileNotFoundException("xlsx file not found: " + xlsxPath);
            }
            if (string.IsNullOrEmpty(etaPath)) throw new ArgumentException("eta_path is required");

            List<Dictionary<int, string>> tableRows = new List<Dictionary<int, string>>();
            using (SpreadsheetDocument doc = SpreadsheetDocument.Open(xlsxPath, false))
            {
                WorkbookPart wbPart = doc.WorkbookPart;
                SharedStringTablePart sst = wbPart.SharedStringTablePart;
                Sheet targetSheet = null;
                foreach (Sheet s in wbPart.Workbook.Descendants<Sheet>())
                {
                    if (string.IsNullOrEmpty(sheetName) ||
                        string.Equals(s.Name != null ? s.Name.Value : "", sheetName, StringComparison.OrdinalIgnoreCase))
                    {
                        targetSheet = s;
                        break;
                    }
                }
                if (targetSheet == null) throw new ArgumentException("Sheet not found: " + sheetName);

                WorksheetPart wsPart = (WorksheetPart)wbPart.GetPartById(targetSheet.Id);
                SheetData sd = wsPart.Worksheet.GetFirstChild<SheetData>();
                if (sd != null)
                {
                    foreach (Row r in sd.Elements<Row>())
                    {
                        Dictionary<int, string> rowMap = new Dictionary<int, string>();
                        int fallbackCol = 0;
                        foreach (Cell c in r.Elements<Cell>())
                        {
                            int ci = (c.CellReference != null) ? GetColIndex(c.CellReference.Value) : fallbackCol;
                            rowMap[ci] = GetCellText(c, sst).Trim();
                            fallbackCol = ci + 1;
                        }
                        if (rowMap.Count > 0) tableRows.Add(rowMap);
                    }
                }
            }

            // Detect header row
            int headerRowIdx = -1;
            int colMa = -1, colTen = -1, colDv = -1, colKl = -1, colVl = -1, colNc = -1, colM = -1;
            for (int r = 0; r < Math.Min(tableRows.Count, 20); r++)
            {
                foreach (KeyValuePair<int, string> kv in tableRows[r])
                {
                    string h = kv.Value.ToLowerInvariant();
                    if (h.Contains("mã") || h == "ma" || h.Contains("code")) colMa = kv.Key;
                    else if (h.Contains("tên công") || h.Contains("ten cong") || h.Contains("nội dung") || h == "ten") colTen = kv.Key;
                    else if (h.Contains("đơn vị") || h.Contains("don vi") || h == "đvt" || h == "dvt" || h == "unit") colDv = kv.Key;
                    else if (h.Contains("khối lượng") || h.Contains("khoi luong") || h == "kl" || h == "qty") colKl = kv.Key;
                    else if (h.Contains("đg vl") || h.Contains("đg vật liệu") || h.Contains("dg_vl")) colVl = kv.Key;
                    else if (h.Contains("đg nc") || h.Contains("đg nhân công") || h.Contains("dg_nc")) colNc = kv.Key;
                    else if (h.Contains("đg máy") || h.Contains("dg_m")) colM = kv.Key;
                }
                if (colMa >= 0 && colKl >= 0)
                {
                    headerRowIdx = r;
                    break;
                }
                colMa = colTen = colDv = colKl = colVl = colNc = colM = -1;
            }

            if (headerRowIdx < 0)
            {
                // Fallback positional: A=STT, B=Ma, C=Ten, D=DonVi, E=KL
                headerRowIdx = 0;
                colMa = 1; colTen = 2; colDv = 3; colKl = 4;
            }

            JArray itemsArr = new JArray();
            for (int r = headerRowIdx + 1; r < tableRows.Count; r++)
            {
                Dictionary<int, string> row = tableRows[r];
                string ma = row.ContainsKey(colMa) ? row[colMa] : "";
                string klStr = row.ContainsKey(colKl) ? row[colKl] : "";
                if (string.IsNullOrEmpty(ma)) continue;

                double kl = 0;
                double.TryParse(klStr, NumberStyles.Any, CultureInfo.InvariantCulture, out kl);

                JObject item = new JObject();
                item["ma"] = ma;
                item["kl"] = kl;
                if (colTen >= 0 && row.ContainsKey(colTen) && !string.IsNullOrEmpty(row[colTen])) item["ten"] = row[colTen];
                if (colDv >= 0 && row.ContainsKey(colDv) && !string.IsNullOrEmpty(row[colDv])) item["don_vi"] = row[colDv];
                if (colVl >= 0 && row.ContainsKey(colVl) && !string.IsNullOrEmpty(row[colVl])) item["dg_vl"] = EtaDbService.ToDouble(row[colVl]);
                if (colNc >= 0 && row.ContainsKey(colNc) && !string.IsNullOrEmpty(row[colNc])) item["dg_nc"] = EtaDbService.ToDouble(row[colNc]);
                if (colM >= 0 && row.ContainsKey(colM) && !string.IsNullOrEmpty(row[colM])) item["dg_m"] = EtaDbService.ToDouble(row[colM]);
                itemsArr.Add(item);
            }

            JObject hmObj = new JObject();
            hmObj["id"] = "HM1";
            hmObj["name"] = string.IsNullOrEmpty(hangMucName) ? "Hạng mục 1" : hangMucName;
            hmObj["items"] = itemsArr;
            JArray hmArr = new JArray();
            hmArr.Add(hmObj);

            if (EtaEtaxService.IsEtaxPath(etaPath))
            {
                return EtaEtaxService.CreateEtax(etaPath, projectName, tinhTp, hmArr, dgexPath, overwrite, null);
            }
            return EtaProjectService.CreateProject(etaPath, projectName, tinhTp, null, hmArr, dgexPath, overwrite);
        }
    }
}
