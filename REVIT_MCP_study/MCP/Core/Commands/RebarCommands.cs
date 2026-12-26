using System;
using System.Collections.Generic;
using System.Linq;
using Autodesk.Revit.DB;
using Autodesk.Revit.DB.Structure;
using Newtonsoft.Json.Linq;
using RevitMCP.Models;

namespace RevitMCP.Core
{
    public partial class CommandExecutor
    {
        private object CreateNativeRebar(JObject parameters)
        {
            Document doc = _uiApp.ActiveUIDocument.Document;
            
            FamilySymbol symbol = GetOrCreateBeamSymbol(doc, 200, 500);
            if (symbol == null) throw new Exception("Không tìm thấy family dầm.");
            
            RebarBarType type16 = GetRebarType(doc, 16);
            RebarBarType type8 = GetRebarType(doc, 8);
            
            using (Transaction t = new Transaction(doc, "Create Native Rebar"))
            {
                t.Start();
                if (!symbol.IsActive) symbol.Activate();
                
                Level level = new FilteredElementCollector(doc).OfClass(typeof(Level)).Cast<Level>().FirstOrDefault();
                if (level == null) throw new Exception("Không tìm thấy Level");
                
                XYZ p1 = new XYZ(0, 0, 0);
                XYZ p2 = new XYZ(4000.0 / 304.8, 0, 0);
                Curve curve = Line.CreateBound(p1, p2);
                
                FamilyInstance beam = doc.Create.NewFamilyInstance(curve, symbol, level, StructuralType.Beam);
                
                double cover = 30.0 / 304.8;
                double w = 200.0 / 304.8;
                double h = 500.0 / 304.8;
                
                if (type16 != null)
                {
                    Action<XYZ, XYZ> createStraight = (start, end) =>
                    {
                        IList<Curve> curves = new List<Curve> { Line.CreateBound(start, end) };
                        // CreateFromCurves(Document doc, RebarStyle style, RebarBarType barType, Element host, XYZ norm, IList<Curve> curves, BarTerminationsData barTerminationsData, bool useExistingShapeIfPossible, bool createNewShape)
                        Rebar.CreateFromCurves(doc, RebarStyle.Standard, type16, beam, XYZ.BasisY, curves, new BarTerminationsData(), true, true);
                    };
                    
                    createStraight(new XYZ(0, -w/2 + cover, h/2 - cover), new XYZ(4000.0/304.8, -w/2 + cover, h/2 - cover));
                    createStraight(new XYZ(0, w/2 - cover, h/2 - cover), new XYZ(4000.0/304.8, w/2 - cover, h/2 - cover));
                    createStraight(new XYZ(0, -w/2 + cover, -h/2 + cover), new XYZ(4000.0/304.8, -w/2 + cover, -h/2 + cover));
                    createStraight(new XYZ(0, w/2 - cover, -h/2 + cover), new XYZ(4000.0/304.8, w/2 - cover, -h/2 + cover));
                }
                
                if (type8 != null)
                {
                    double spc = 200.0 / 304.8;
                    double x = 100.0 / 304.8;
                    while (x < (4000.0 / 304.8 - 100.0 / 304.8))
                    {
                        IList<Curve> stirrupCurves = new List<Curve>
                        {
                            Line.CreateBound(new XYZ(x, -w/2 + cover, h/2 - cover), new XYZ(x, w/2 - cover, h/2 - cover)),
                            Line.CreateBound(new XYZ(x, w/2 - cover, h/2 - cover), new XYZ(x, w/2 - cover, -h/2 + cover)),
                            Line.CreateBound(new XYZ(x, w/2 - cover, -h/2 + cover), new XYZ(x, -w/2 + cover, -h/2 + cover)),
                            Line.CreateBound(new XYZ(x, -w/2 + cover, -h/2 + cover), new XYZ(x, -w/2 + cover, h/2 - cover))
                        };
                        Rebar.CreateFromCurves(doc, RebarStyle.StirrupTie, type8, beam, XYZ.BasisX, stirrupCurves, new BarTerminationsData(), true, true);
                        x += spc;
                    }
                }
                t.Commit();
            }
            
            return new { success = true, message = "Đã tạo dầm 200x500 và cốt thép thật." };
        }
        
        private FamilySymbol GetOrCreateBeamSymbol(Document doc, double widthMm, double heightMm)
        {
            double w_ft = widthMm / 304.8;
            double h_ft = heightMm / 304.8;
            
            var collector = new FilteredElementCollector(doc).OfCategory(BuiltInCategory.OST_StructuralFraming).WhereElementIsElementType().Cast<FamilySymbol>();
            var base_symbol = collector.FirstOrDefault();
            if (base_symbol == null) return null;
            
            string name = $"Beam_{widthMm}x{heightMm}";
            var existing = collector.FirstOrDefault(s => s.Name == name);
            if (existing != null) return existing;
            
            FamilySymbol newSymbol = null;
            using (Transaction t = new Transaction(doc, "Duplicate Symbol"))
            {
                t.Start();
                newSymbol = base_symbol.Duplicate(name) as FamilySymbol;
                var bp = newSymbol.LookupParameter("b") ?? newSymbol.LookupParameter("Width");
                var hp = newSymbol.LookupParameter("h") ?? newSymbol.LookupParameter("Height");
                if (bp != null && !bp.IsReadOnly) bp.Set(w_ft);
                if (hp != null && !hp.IsReadOnly) hp.Set(h_ft);
                t.Commit();
            }
            return newSymbol;
        }
        
        private RebarBarType GetRebarType(Document doc, double diameterMm)
        {
            double d_ft = diameterMm / 304.8;
            var collector = new FilteredElementCollector(doc).OfClass(typeof(RebarBarType)).Cast<RebarBarType>();
            foreach (var bt in collector)
            {
                if (Math.Abs(bt.BarModelDiameter - d_ft) < 0.001) return bt;
            }
            
            var baseType = collector.FirstOrDefault();
            if (baseType == null) return null;
            
            RebarBarType newType = null;
            using (Transaction t = new Transaction(doc, "Duplicate Rebar"))
            {
                t.Start();
                newType = baseType.Duplicate($"D{diameterMm}") as RebarBarType;
                newType.BarModelDiameter = d_ft;
                t.Commit();
            }
            return newType;
        }
    }
}
