using System;
using System.Collections.Generic;
using System.Globalization;
using System.Text;

namespace BlenderKiln
{
    sealed class KilnJsonException : Exception
    {
        public KilnJsonException(string message) : base(message) { }
    }

    /// <summary>
    /// Small strict JSON reader. JsonUtility fills a missing or misspelled field with 0 without a word,
    /// and the manifest check has to tell "metallic is 0" from "metallic is not there".
    /// Objects become Dictionary, arrays List, numbers double.
    /// </summary>
    sealed class KilnJson
    {
        const int MaxDepth = 64;

        readonly string text;
        int at;

        KilnJson(string text) => this.text = text;

        public static object Parse(string text)
        {
            if (text.Length > 0 && text[0] == '\uFEFF') text = text.Substring(1);
            var reader = new KilnJson(text);
            var value = reader.Value(0);
            reader.Space();
            if (reader.at < text.Length) throw reader.Fail("extra text after the end");
            return value;
        }

        object Value(int depth)
        {
            if (depth > MaxDepth) throw Fail("nested too deeply");
            Space();
            if (at >= text.Length) throw Fail("the file ends too early");
            switch (text[at])
            {
                case '{': return Object(depth);
                case '[': return Array(depth);
                case '"': return String();
                case 't': return Word("true", true);
                case 'f': return Word("false", false);
                case 'n': return Word("null", null);
                default: return Number();
            }
        }

        Dictionary<string, object> Object(int depth)
        {
            var result = new Dictionary<string, object>(StringComparer.Ordinal);
            at++;
            if (Next('}')) return result;
            while (true)
            {
                Space();
                if (at >= text.Length || text[at] != '"') throw Fail("expected a field name in quotes");
                var key = String();
                Expect(':');
                var value = Value(depth + 1);
                if (result.ContainsKey(key)) throw Fail($"field \"{key}\" appears twice");
                result.Add(key, value);
                if (Next('}')) return result;
                Expect(',');
            }
        }

        List<object> Array(int depth)
        {
            var result = new List<object>();
            at++;
            if (Next(']')) return result;
            while (true)
            {
                result.Add(Value(depth + 1));
                if (Next(']')) return result;
                Expect(',');
            }
        }

        string String()
        {
            var result = new StringBuilder();
            at++;
            while (true)
            {
                if (at >= text.Length) throw Fail("a text value has no closing quote");
                var c = text[at++];
                if (c == '"') return result.ToString();
                if (c < ' ') throw Fail("line break or control character inside a text value");
                if (c != '\\')
                {
                    result.Append(c);
                    continue;
                }

                if (at >= text.Length) throw Fail("a text value has no closing quote");
                c = text[at++];
                switch (c)
                {
                    case '"': case '\\': case '/': result.Append(c); break;
                    case 'b': result.Append('\b'); break;
                    case 'f': result.Append('\f'); break;
                    case 'n': result.Append('\n'); break;
                    case 'r': result.Append('\r'); break;
                    case 't': result.Append('\t'); break;
                    case 'u':
                        if (at + 4 > text.Length || !ushort.TryParse(text.Substring(at, 4),
                                NumberStyles.AllowHexSpecifier, CultureInfo.InvariantCulture, out var code))
                            throw Fail("bad \\u code");
                        result.Append((char)code);
                        at += 4;
                        break;
                    default: throw Fail($"unknown escape \\{c}");
                }
            }
        }

        object Word(string word, object value)
        {
            if (string.CompareOrdinal(text, at, word, 0, word.Length) != 0) throw Fail("unexpected text");
            at += word.Length;
            return value;
        }

        object Number()
        {
            var start = at;
            if (Peek('-')) at++;
            if (Peek('0')) at++;
            else Digits();
            if (Peek('.'))
            {
                at++;
                Digits();
            }

            if (Peek('e') || Peek('E'))
            {
                at++;
                if (Peek('+') || Peek('-')) at++;
                Digits();
            }

            return double.Parse(text.Substring(start, at - start), NumberStyles.Float, CultureInfo.InvariantCulture);
        }

        void Digits()
        {
            var start = at;
            while (at < text.Length && text[at] >= '0' && text[at] <= '9') at++;
            if (at == start) throw Fail("unexpected text where a value should be");
        }

        bool Peek(char c) => at < text.Length && text[at] == c;

        bool Next(char c)
        {
            Space();
            if (!Peek(c)) return false;
            at++;
            return true;
        }

        void Expect(char c)
        {
            if (!Next(c)) throw Fail($"expected '{c}'");
        }

        void Space()
        {
            while (at < text.Length && (text[at] == ' ' || text[at] == '\t' || text[at] == '\r' || text[at] == '\n'))
                at++;
        }

        KilnJsonException Fail(string message)
        {
            int line = 1, column = 1;
            for (var i = 0; i < at && i < text.Length; i++)
            {
                if (text[i] == '\n')
                {
                    line++;
                    column = 1;
                }
                else column++;
            }

            return new KilnJsonException($"line {line}, column {column}: {message}");
        }
    }
}
