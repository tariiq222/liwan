/** The support entry token. This comment is its normative specification.
 *
 * The Liwan control plane signs a token that lets one named employee enter one customer workspace, once, within 60
 * seconds. That workspace verifies it with a public key and opens a support session. The signer is
 * `./support-entry-server.ts`. The verifier belongs to the workspace and is written from this text;
 * `fixtures/support-entry.json` holds the cases it must agree with, each with its verdict and reason code. Tests read that file
 * in place, Python tests included: never copy it into an addon, because addons ship in customer images.
 *
 * "Full match" below means the whole string, with nothing before or after. In Python use `re.fullmatch`: `$` with
 * `re.match` also accepts a trailing newline. Character classes are ASCII, exactly as written.
 *
 * 1. TOKEN
 *   token         = kid "." payload "." signature      exactly three parts, none empty
 *   kid           = full match of [A-Za-z0-9_-]{1,32}
 *   payload       = base64url( UTF-8 bytes of the canonical JSON of section 3 )
 *   signature     = base64url( the 64-byte Ed25519 signature, RFC 8032, of the signing input )
 *   signing input = the UTF-8 bytes of "liwan-support-entry" LF kid "." payload
 *                   LF is the single byte 0x0A. `payload` is the encoded segment exactly as it stands in the token,
 *                   not the decoded JSON. The first line separates these signatures from any other use of the key.
 *   base64url     = RFC 4648 section 5 alphabet (A-Z a-z 0-9 - _) without padding, in canonical form: decoding a segment
 *                   and encoding the bytes again gives the identical segment. That one comparison refuses "=", "+", "/",
 *                   whitespace, any foreign character and non-zero trailing bits. Do it explicitly: common decoders
 *                   (Python `urlsafe_b64decode`, Node `Buffer`) silently skip or ignore most of these.
 *   A legal token is therefore ASCII. There is no separate ASCII check: section 6 refuses a non-ASCII character in the kid as
 *   `malformed` and one in the payload or the signature as `bad_encoding`.
 *
 * 2. KEYS
 *   The private key is the raw 32-byte Ed25519 seed and the public key the raw 32-byte public key, both in canonical
 *   base64url as above (43 characters). The signer reads SUPPORT_ENTRY_SIGNING_KEY (the private key) and
 *   SUPPORT_ENTRY_SIGNING_KEY_ID (the kid). A verifier holds a map from kid to public key, so two keys can overlap
 *   during a rotation. Look the kid up among the configured entries only: "__proto__" is a well-formed kid.
 *
 *   The two keys look identical. A seed pasted into a workspace's public-key setting is handed to that customer, who can then
 *   sign entries to every workspace that trusts the pair, and the only symptom is `bad_signature`. Copy the public key from
 *   the tool that derives it, and replace the pair if the seed was ever in the wrong setting. Every environment has its own pair.
 *
 *   Keys are checked when the configuration is loaded, before any token. A malformed or refused entry is a configuration
 *   error that names the setting and never its value; it is not a token verdict and has no reason code.
 *   - The workspace's loader and the control plane's settings reader both refuse a kid that starts with "test-", and the test
 *     key of the fixtures under any kid. Compare the public key by value (the control plane derives it from the seed):
 *     KU1RwJo9y_Qkrx28M0uaV4bmXkNtMf8LWbGjgU4ncys. `createSupportEntrySigner` itself accepts both, because the tests sign with them.
 *   - The workspace's loader also refuses a public key of small order. Anyone can make signatures that verify against such a
 *     key, without a private key, and a library may accept it: under Python's `cryptography`, OpenSSL 3.2 (`cryptography` 42,
 *     Odoo's environment) and OpenSSL 4.0 accepted forged signatures for all 14 encodings. To test for it, clear the top bit
 *     of the last byte, read the 32 bytes as a little-endian integer and reduce it modulo 2^255-19. The key is of small order
 *     when the result is 0 (32 zero bytes are such a key), 1, 2^255-20, or one of these two, given as little-endian bytes in hex:
 *       26e8958fc2b227b045c3f489f2ef98f0d5dfac05d3c63339b13802886d53fc05
 *       c7176a703d4dd84fba3c0b760d10670f2a2053fa2c39ccc64ec7fd7792ac037a
 *   `public_keys_no_deployment_may_configure` in the fixtures lists the test key and all 14 encodings of small order.
 *
 * 3. PAYLOAD
 *   {"employee":{"id":7,"name":"..."},"entry_id":"...","exp":1800000060,"iat":1800000000,"workspace_id":"..."}
 *   Every claim is required, and no other key may appear at either level ("reason" and "__proto__" included).
 *   employee.id    integer, 1 to 2^53-1: the employee's user id in Liwan's own workspace.
 *   employee.name  string of 1 to 120 Unicode code points (not UTF-16 units, not bytes, and not normalised or trimmed).
 *                  The customer reads it in a list, so it must be visible and must not reorder the text around it. Both rules
 *                  are lists of code points. Use these lists, not Unicode categories, `trim` or `strip`: those differ between
 *                  languages and between Unicode versions.
 *                  Refused anywhere: U+0000-001F and U+007F-009F (controls), U+2028-2029 (line and paragraph separators),
 *                  U+202A-202E and U+2066-2069 (bidirectional embeddings, overrides and isolates), U+D800-DFFF (surrogates).
 *                  Not visible: U+0020, U+00A0, U+00AD, U+034F, U+061C, U+115F-1160, U+1680, U+17B4-17B5, U+180B-180F,
 *                  U+2000-200F, U+202F, U+205F-2065, U+206A-206F, U+2800, U+3000, U+3164, U+FE00-FE0F, U+FEFF, U+FFA0,
 *                  U+FFF0-FFFB, U+1BCA0-1BCA3, U+1D173-1D17A, U+E0000-E0FFF. These are legal inside a name (Arabic and Persian
 *                  names use U+200C, U+200D, U+200E, U+200F and U+061C), but at least one character must not be in this list.
 *   entry_id       this entry's own id, a full match of [0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}.
 *   workspace_id   the workspace it opens (the audience), the same pattern.
 *   iat, exp       integers, 0 to 2^53-1: Unix seconds of issue and of expiry.
 *   An integer is a JSON number, never a string or a boolean (in Python `True` passes `isinstance(value, int)`).
 *
 *   Canonical JSON is the one accepted spelling of a value:
 *   - object keys sorted by code point at every level (JavaScript's default sort compares UTF-16 units instead), no key twice;
 *   - no whitespace between tokens;
 *   - numbers are integers within -(2^53-1) to 2^53-1, spelled 0 or a full match of -?[1-9][0-9]* (so no "-0", "1.0", "1e3");
 *   - strings escape only the quotation mark as \", the backslash as \\, U+0008 \b, U+0009 \t, U+000A \n, U+000C \f,
 *     U+000D \r, and the other code points below U+0020 as \u00xx with lowercase hex digits. Everything else, "/", U+007F,
 *     U+2028 and all non-ASCII text included, is written raw in UTF-8;
 *   - no surrogate code point in any string or key. An escaped pair such as \ud83d\ude00 is an escape of one printable
 *     character, so it is not canonical either.
 *   To check it, parse the text, refuse a number that is not an integer in range and a string holding a surrogate, then
 *   serialise the value by these rules and compare the bytes with the decoded payload. In Python the serialisation is
 *   `json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))`.
 *
 * 4. LIFETIME AND CLOCK
 *   0 < exp - iat <= 60. The signer always sets exp = iat + 60. `now` is the verifier's clock in whole Unix seconds,
 *   rounded down. A token is in time while iat - 30 <= now < exp.
 *
 * 5. SIZE
 *   A token is at most 2048 characters, counted in Unicode code points of the received string. The largest legal token has
 *   1022: a 32-character kid, two dots, 86 characters of signature and 902 of payload. That payload is 676 bytes: 480 for a
 *   name of 120 four-byte characters (the two-byte escapes \" and \\ are shorter, and control characters are refused),
 *   72 for two ids, 48 for three 16-digit integers and 76 for the fixed text. The bound leaves twice that, and the request
 *   body {"token":"..."} around it stays under 2.1 KiB.
 *
 * 6. VERIFICATION
 *   Input: the token string, the kid to public key map, the workspace's own id and `now`. Run the steps in this order and
 *   stop at the first that fails: it fixes the reason code. An error raised by a decoder, a parser (a nesting limit
 *   included) or the signature library is that step's refusal, never a crash.
 *   The signature check is RFC 8032 verification without the cofactor, as OpenSSL does it, with the scalar below the group order.
 *   A verifier that follows ZIP 215 accepts more signatures and is not one for this format.
 *    1  too_long           more than 2048 code points
 *    2  malformed          splitting on "." does not give exactly three non-empty parts, or the kid does not match
 *    3  unknown_key        the kid is not configured
 *    4  bad_encoding       payload or signature is not canonical base64url, or the signature is not 64 bytes
 *    5  bad_signature      the signature does not verify over the signing input. Nothing before this step reads the payload
 *    6  bad_payload        the payload bytes are not valid UTF-8, or the text is not RFC 8259 JSON. Decode strictly, without
 *                          replacement and without dropping a byte order mark (Python: `bytes.decode('utf-8')`, then parse the
 *                          string; `json.loads(bytes)` guesses other encodings). A byte order mark, NaN, Infinity, a raw
 *                          control character in a string and trailing text are not JSON (Python: refuse through `parse_constant`)
 *    7  non_canonical      the JSON is not canonical as section 3 defines it
 *    8  bad_claims         the payload is not the object of section 3: not an object, a missing or unknown key, a wrong type,
 *                          an integer out of range (negative times included), a bad name or a bad id
 *    9  bad_lifetime       exp - iat is not within 1 to 60
 *   10  foreign_workspace  workspace_id is not the verifying workspace's own id. A workspace without an id refuses every token
 *   11  not_yet_valid      iat > now + 30
 *       expired            now >= exp (both cannot hold at once, because exp > iat)
 *   The codes are for tests and logs. The workspace answers one public code for all of them, and logs no token.
 *   A signed payload nested deeper than a parser allows may give bad_payload, non_canonical or bad_claims, depending on the
 *   parser. It is refused either way, and only the key holder can make one, so the fixtures hold no such case.
 *
 * 7. AFTER VERIFICATION
 *   A token that passes is authentic; it does not open a session by itself. In one transaction the workspace also
 *   - checks the customer's support switch in its own database, and refuses when it is off;
 *   - records entry_id under a unique constraint, and refuses an id already recorded. That is what makes the token single use.
 *     Key the record on entry_id, never on the token or its signature.
 *   A record of a spent entry_id is kept at least until the token's exp has passed; removing it earlier reopens replay.
 */
import { z } from 'zod'

export const SUPPORT_ENTRY_SIGNING_PREFIX = 'liwan-support-entry\n'
/** The lifetime the signer gives, and the longest a verifier accepts. */
export const SUPPORT_ENTRY_TTL_SECONDS = 60
/** How far in the future `iat` may lie, for a verifier whose clock is behind. */
export const SUPPORT_ENTRY_CLOCK_TOLERANCE_SECONDS = 30
export const SUPPORT_ENTRY_TOKEN_MAX_LENGTH = 2048
export const SUPPORT_ENTRY_NAME_MAX_LENGTH = 120

/** Every reason a token is refused, in the order the verification steps give them. */
export const SUPPORT_ENTRY_REFUSALS = [
  'too_long', 'malformed', 'unknown_key', 'bad_encoding', 'bad_signature', 'bad_payload', 'non_canonical', 'bad_claims',
  'bad_lifetime', 'foreign_workspace', 'not_yet_valid', 'expired',
] as const
export type SupportEntryRefusal = (typeof SUPPORT_ENTRY_REFUSALS)[number]

export const supportEntryKeyIdSchema = z.string().regex(/^[A-Za-z0-9_-]{1,32}$/)

const id = z.string().regex(/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/)
const unixSeconds = z.number().int().min(0)
// The two lists of section 3. With the `u` flag a surrogate matches only when it stands alone; a pair is one character.
const FORBIDDEN_IN_NAME = /[\u0000-\u001f\u007f-\u009f\u2028-\u202e\u2066-\u2069\ud800-\udfff]/u
const VISIBLE = /[^\u0020\u00a0\u00ad\u034f\u061c\u115f\u1160\u1680\u17b4\u17b5\u180b-\u180f\u2000-\u200f\u202f\u205f-\u2065\u206a-\u206f\u2800\u3000\u3164\ufe00-\ufe0f\ufeff\uffa0\ufff0-\ufffb\u{1bca0}-\u{1bca3}\u{1d173}-\u{1d17a}\u{e0000}-\u{e0fff}]/u
const employeeName = z.string()
  .refine(name => [...name].length <= SUPPORT_ENTRY_NAME_MAX_LENGTH, { message: 'support_entry_name_too_long' })
  .refine(name => !FORBIDDEN_IN_NAME.test(name), { message: 'support_entry_name_forbidden_character' })
  .refine(name => VISIBLE.test(name), { message: 'support_entry_name_not_visible' })

/** What the caller of the signer supplies: who enters, which workspace, and the entry's own id. */
export const supportEntryClaimsSchema = z.strictObject({
  entry_id: id, workspace_id: id,
  employee: z.strictObject({ id: z.number().int().min(1), name: employeeName }),
})
export type SupportEntryClaims = z.infer<typeof supportEntryClaimsSchema>

/** The signed payload: step 8 above. The lifetime, the audience and the clock are later steps, not part of this shape. */
export const supportEntryPayloadSchema = supportEntryClaimsSchema.extend({ iat: unixSeconds, exp: unixSeconds })
export type SupportEntryPayload = z.infer<typeof supportEntryPayloadSchema>
