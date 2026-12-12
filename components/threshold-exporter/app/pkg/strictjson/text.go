package strictjson

import (
	"fmt"
	"unicode/utf8"
)

// CheckText refuses JSON text that encoding/json would read by replacing
// part of it with U+FFFD (#4722): bytes that are not UTF-8, and a \u escape
// of a surrogate (\uD800-\uDFFF) that is not one half of a valid pair. Either
// lets two different bodies read as the same value, without an error.
// Decode runs it first; it is exported for a reader that walks JSON tokens
// itself (da-guard's key list).
//
// RFC 8259 §8.1 requires UTF-8 for JSON exchanged outside a closed
// ecosystem, RFC 7493 (I-JSON) §2.1 forbids unpaired surrogates, and Go's
// encoding/json/v2 refuses invalid UTF-8 by default.
func CheckText(data []byte) error {
	if !utf8.Valid(data) {
		return fmt.Errorf("not valid UTF-8 (byte %d)", firstInvalidUTF8(data))
	}
	return checkSurrogates(data)
}

func firstInvalidUTF8(b []byte) int {
	for i := 0; i < len(b); {
		r, n := utf8.DecodeRune(b[i:])
		if r == utf8.RuneError && n == 1 {
			return i
		}
		i += n
	}
	return len(b)
}

// checkSurrogates walks the escapes in the JSON strings: a high surrogate
// (\uD800-\uDBFF) must be followed at once by a low one (\uDC00-\uDFFF), and a
// low one alone is refused. Outside a string no backslash is valid JSON, and
// the decode that follows refuses it.
func checkSurrogates(data []byte) error {
	in := false
	for i := 0; i < len(data); i++ {
		c := data[i]
		if !in {
			in = c == '"'
			continue
		}
		switch c {
		case '"':
			in = false
		case '\\':
			if i+1 < len(data) && data[i+1] == 'u' {
				r, ok := hex4(data, i+2)
				switch {
				case ok && r >= 0xD800 && r <= 0xDBFF:
					if i+7 < len(data) && data[i+6] == '\\' && data[i+7] == 'u' {
						if r2, ok2 := hex4(data, i+8); ok2 && r2 >= 0xDC00 && r2 <= 0xDFFF {
							i += 11
							continue
						}
					}
					return fmt.Errorf("an unpaired surrogate escape \\u%04X at byte %d", r, i)
				case ok && r >= 0xDC00 && r <= 0xDFFF:
					return fmt.Errorf("an unpaired surrogate escape \\u%04X at byte %d", r, i)
				}
				i += 5
				continue
			}
			i++ // the escaped character
		}
	}
	return nil
}

func hex4(b []byte, at int) (rune, bool) {
	if at+4 > len(b) {
		return 0, false
	}
	var r rune
	for _, c := range b[at : at+4] {
		r <<= 4
		switch {
		case c >= '0' && c <= '9':
			r |= rune(c - '0')
		case c >= 'a' && c <= 'f':
			r |= rune(c-'a') + 10
		case c >= 'A' && c <= 'F':
			r |= rune(c-'A') + 10
		default:
			return 0, false
		}
	}
	return r, true
}
