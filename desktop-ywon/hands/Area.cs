// Объяснение видимой части активного окна. Ни наведения, ни кликов, ни ввода.
using System;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Imaging;
using System.Linq;
using System.Windows.Automation;

static partial class Screen4b
{
    static Rectangle AreaBox(Rectangle window, string area, Point p)
    {
        int w = window.Width, h = window.Height;
        if (area == "window") return window;
        if (area == "cursor")
        {
            if (!window.Contains(p)) throw new ArgumentException("cursor outside window");
            return Rectangle.Intersect(window, new Rectangle(p.X - 280, p.Y - 110, 560, 220));
        }
        int left = 0, top = 0, right = w, bottom = h;
        switch (area)
        {
            case "center": left = w/4; top = h/4; right = w-w/4; bottom = h-h/4; break;
            case "left": right = w/2; break;
            case "right": left = w/2; break;
            case "top": bottom = h/2; break;
            case "bottom": top = h/2; break;
            case "top-left": right = w/2; bottom = h/2; break;
            case "top-right": left = w/2; bottom = h/2; break;
            case "bottom-left": right = w/2; top = h/2; break;
            case "bottom-right": left = w/2; top = h/2; break;
            default: throw new ArgumentException("unknown area");
        }
        return new Rectangle(window.Left + left, window.Top + top, right-left, bottom-top);
    }

    static Point CursorIn(IntPtr h)
    {
        POINT p;
        if (!GetCursorPos(out p) || GetAncestor(WindowFromPoint(p), 2) != h)
            throw new ArgumentException("cursor outside active window");
        return new Point(p.X, p.Y);
    }

    static Dictionary<string, object> AreaItem(AutomationElement el, string type, Rectangle area)
    {
        var c = el.Current;
        if (c.IsOffscreen) return null;
        // Даже за границей выбранной области наличие пароля блокирует разбор.
        if (c.IsPassword) return new Dictionary<string,object> { {"password_field",true}, {"name",""} };
        switch (type)
        {
            case "Button": case "SplitButton": case "CheckBox": case "RadioButton": case "ComboBox":
            case "TabItem": case "MenuItem": case "Text": case "ProgressBar": case "Slider":
            case "Edit": case "Hyperlink": case "StatusBar": break;
            default: return null;
        }
        var b = c.BoundingRectangle;
        if (b.IsEmpty || double.IsInfinity(b.X) || double.IsInfinity(b.Y) || b.Width < 1 || b.Height < 1) return null;
        var box = new Rectangle((int)b.X, (int)b.Y, (int)b.Width, (int)b.Height);
        if (!area.IntersectsWith(box)) return null;
        // Не запрашиваем ValuePattern и TextPattern. Содержимое полей и списков для ответа не нужно.
        string name = type == "Edit" || type == "ComboBox" ? "" : (c.Name ?? "");
        if (name.Length > 280) name = name.Substring(0,280);
        var item = new Dictionary<string,object> {
            {"type",type}, {"name",name}, {"rect",new[]{box.Left,box.Top,box.Width,box.Height}}, {"disabled",!c.IsEnabled}
        };
        object pat;
        if ((type == "CheckBox" || type == "Button" || type == "MenuItem") && el.TryGetCurrentPattern(TogglePattern.Pattern,out pat))
        {
            var state = ((TogglePattern)pat).Current.ToggleState;
            if (state != ToggleState.Indeterminate) item["checked"] = state == ToggleState.On;
        }
        if ((type == "RadioButton" || type == "TabItem") && el.TryGetCurrentPattern(SelectionItemPattern.Pattern,out pat))
            item["selected"] = ((SelectionItemPattern)pat).Current.IsSelected;
        return item;
    }

    public static Dictionary<string,object> InspectArea(IntPtr h, string area, bool ocr)
    {
        var r = ActiveBounds(h);
        var window = Rectangle.FromLTRB(r.Left,r.Top,r.Right,r.Bottom);
        var p = area == "cursor" ? CursorIn(h) : Point.Empty;
        var box = AreaBox(window, area, p);
        var data = ReadA11y(h,400,true,false,false,box);
        var items = (List<Dictionary<string,object>>)data["items"];
        data["area"] = new[]{box.X,box.Y,box.Width,box.Height};
        data["windowRect"] = new[]{window.X,window.Y,window.Width,window.Height};
        if (area == "cursor") data["point"] = new[]{p.X,p.Y};
        if (ocr && !true.Equals(data["truncated"]) && !items.Any(i=>i.ContainsKey("password_field")))
        {
            if (!ActiveBounds(h).Equals(r)) throw new ArgumentException("area changed");
            using (var bmp = Grab(h,r,true))
            using (var crop = bmp.Clone(new Rectangle(box.X-r.Left,box.Y-r.Top,box.Width,box.Height),PixelFormat.Format32bppArgb))
            {
                data["lines"] = Ocr.Recognize(crop,box.Left,box.Top);
                data["mode"] = "ocr";
            }
        }
        if (!ActiveBounds(h).Equals(r)) throw new ArgumentException("window moved during inspection");
        if (area == "cursor")
        {
            var after = CursorIn(h);
            if (Math.Abs(p.X-after.X)>10 || Math.Abs(p.Y-after.Y)>10) throw new ArgumentException("cursor moved");
        }
        return data;
    }
}
