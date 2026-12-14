// SPDX-License-Identifier: GPL-3.0-or-later
using System;
using System.Collections.Generic;
using System.Globalization;
using System.Text;

namespace AvatarPipeline.Variants
{
    /// <summary>
    /// The Variants config files are loaded with JsonUtility, which silently ignores
    /// misspelled keys and leaves missing ones at their defaults. A typo such as
    /// "material_swap" would then build a variant that quietly swaps nothing. This
    /// class parses the same text into plain objects first so the loaders can report
    /// unknown keys (warning), missing required keys and wrong value types (error).
    /// </summary>
    internal sealed class JsonLint
    {
        public readonly List<string> Errors = new List<string>();
        public readonly List<string> Warnings = new List<string>();

        public enum Kind { String, Number, Bool, Array, Object, Null }

        public static Kind KindOf(object node)
        {
            if (node == null) return Kind.Null;
            if (node is string) return Kind.String;
            if (node is double) return Kind.Number;
            if (node is bool) return Kind.Bool;
            if (node is List<object>) return Kind.Array;
            return Kind.Object;
        }

        /// <summary>
        /// Checks one JSON object: every key in <paramref name="required"/> must exist,
        /// any key outside required + optional is reported. Returns the object or null.
        /// </summary>
        public Dictionary<string, object> Object(object node, string where, string[] required, string[] optional)
        {
            var obj = node as Dictionary<string, object>;
            if (obj == null)
            {
                Errors.Add(where + ": expected an object, got " + KindOf(node).ToString().ToLowerInvariant());
                return null;
            }
            foreach (var key in required)
                if (!obj.ContainsKey(key)) Errors.Add(where + ": missing required key \"" + key + "\"");
            foreach (var key in obj.Keys)
            {
                if (Array.IndexOf(required, key) >= 0 || Array.IndexOf(optional, key) >= 0) continue;
                Warnings.Add(where + ": unknown key \"" + key + "\" is ignored (typo?)");
            }
            return obj;
        }

        /// <summary>Checks the type of obj[key] when the key is present.</summary>
        public object Expect(Dictionary<string, object> obj, string key, Kind kind, string where)
        {
            if (obj == null || !obj.ContainsKey(key)) return null;
            var value = obj[key];
            var actual = KindOf(value);
            if (actual != kind)
            {
                Errors.Add(where + "." + key + ": expected " + kind.ToString().ToLowerInvariant() + ", got " + actual.ToString().ToLowerInvariant());
                return null;
            }
            return value;
        }

        /// <summary>Checks obj[key] is an array whose items are all of <paramref name="itemKind"/>.</summary>
        public List<object> ExpectArray(Dictionary<string, object> obj, string key, Kind itemKind, string where)
        {
            var list = Expect(obj, key, Kind.Array, where) as List<object>;
            if (list == null) return null;
            for (int i = 0; i < list.Count; i++)
            {
                var k = KindOf(list[i]);
                if (k != itemKind)
                    Errors.Add(where + "." + key + "[" + i + "]: expected " + itemKind.ToString().ToLowerInvariant() + ", got " + k.ToString().ToLowerInvariant());
            }
            return list;
        }

        // --------------------------------------------------------------------------
        // Parser: objects -> Dictionary<string, object>, arrays -> List<object>,
        // numbers -> double, plus string / bool / null. Strict JSON (no comments).
        // --------------------------------------------------------------------------

        public static object Parse(string text, out string error)
        {
            error = null;
            var p = new Parser(text ?? "");
            try
            {
                p.SkipWs();
                var value = p.ReadValue();
                p.SkipWs();
                if (!p.AtEnd) throw p.Fail("unexpected trailing content");
                return value;
            }
            catch (FormatException e)
            {
                error = e.Message;
                return null;
            }
        }

        sealed class Parser
        {
            readonly string s;
            int i;
            public Parser(string text) { s = text; }
            public bool AtEnd { get { return i >= s.Length; } }

            public FormatException Fail(string what)
            {
                int line = 1, col = 1;
                for (int k = 0; k < i && k < s.Length; k++)
                {
                    if (s[k] == '\n') { line++; col = 1; }
                    else col++;
                }
                return new FormatException("JSON " + what + " at line " + line + ", column " + col);
            }

            public void SkipWs()
            {
                while (i < s.Length && (s[i] == ' ' || s[i] == '\t' || s[i] == '\n' || s[i] == '\r' || s[i] == '\uFEFF')) i++;
            }

            public object ReadValue()
            {
                if (AtEnd) throw Fail("unexpected end");
                char c = s[i];
                if (c == '{') return ReadObject();
                if (c == '[') return ReadArray();
                if (c == '"') return ReadString();
                if (c == 't') { Literal("true"); return true; }
                if (c == 'f') { Literal("false"); return false; }
                if (c == 'n') { Literal("null"); return null; }
                if (c == '-' || (c >= '0' && c <= '9')) return ReadNumber();
                throw Fail("unexpected character '" + c + "'");
            }

            void Literal(string word)
            {
                if (string.CompareOrdinal(s, i, word, 0, word.Length) != 0) throw Fail("invalid literal");
                i += word.Length;
            }

            Dictionary<string, object> ReadObject()
            {
                var obj = new Dictionary<string, object>();
                i++;
                SkipWs();
                if (i < s.Length && s[i] == '}') { i++; return obj; }
                while (true)
                {
                    SkipWs();
                    if (AtEnd || s[i] != '"') throw Fail("expected a key string");
                    var key = ReadString();
                    SkipWs();
                    if (AtEnd || s[i] != ':') throw Fail("expected ':'");
                    i++;
                    SkipWs();
                    if (obj.ContainsKey(key)) throw Fail("duplicate key \"" + key + "\"");
                    obj[key] = ReadValue();
                    SkipWs();
                    if (AtEnd) throw Fail("unterminated object");
                    if (s[i] == ',') { i++; continue; }
                    if (s[i] == '}') { i++; return obj; }
                    throw Fail("expected ',' or '}'");
                }
            }

            List<object> ReadArray()
            {
                var list = new List<object>();
                i++;
                SkipWs();
                if (i < s.Length && s[i] == ']') { i++; return list; }
                while (true)
                {
                    SkipWs();
                    list.Add(ReadValue());
                    SkipWs();
                    if (AtEnd) throw Fail("unterminated array");
                    if (s[i] == ',') { i++; continue; }
                    if (s[i] == ']') { i++; return list; }
                    throw Fail("expected ',' or ']'");
                }
            }

            string ReadString()
            {
                var sb = new StringBuilder();
                i++;
                while (true)
                {
                    if (AtEnd) throw Fail("unterminated string");
                    char c = s[i++];
                    if (c == '"') return sb.ToString();
                    if (c != '\\') { sb.Append(c); continue; }
                    if (AtEnd) throw Fail("unterminated escape");
                    char e = s[i++];
                    switch (e)
                    {
                        case '"': sb.Append('"'); break;
                        case '\\': sb.Append('\\'); break;
                        case '/': sb.Append('/'); break;
                        case 'b': sb.Append('\b'); break;
                        case 'f': sb.Append('\f'); break;
                        case 'n': sb.Append('\n'); break;
                        case 'r': sb.Append('\r'); break;
                        case 't': sb.Append('\t'); break;
                        case 'u':
                            if (i + 4 > s.Length) throw Fail("bad unicode escape");
                            sb.Append((char)int.Parse(s.Substring(i, 4), NumberStyles.HexNumber, CultureInfo.InvariantCulture));
                            i += 4;
                            break;
                        default: throw Fail("bad escape");
                    }
                }
            }

            double ReadNumber()
            {
                int start = i;
                while (i < s.Length && "+-0123456789.eE".IndexOf(s[i]) >= 0) i++;
                double d;
                if (!double.TryParse(s.Substring(start, i - start), NumberStyles.Float, CultureInfo.InvariantCulture, out d))
                    throw Fail("invalid number");
                return d;
            }
        }
    }
}
