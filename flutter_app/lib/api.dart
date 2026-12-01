import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:flutter/foundation.dart';
import 'package:http/http.dart' as http;

import 'firebase_rest.dart';
import 'store.dart';

class ApiException implements Exception {
  final int status;
  final String message;
  ApiException(this.status, this.message);
  @override
  String toString() => message;
}

const String kDefaultApiUrl = String.fromEnvironment(
  'API_BASE_URL',
  defaultValue: '',
);

/// REST client for the CareChain backend. Supports local (password) and Firebase sign-in; the backend decides
/// which modes are enabled (GET /auth/config). Tokens are kept in secure storage.
class Api extends ChangeNotifier {
  Api({http.Client? client, KeyValueStore? store})
    : _client = client ?? http.Client(),
      _store = store ?? SecureKeyValueStore();

  final http.Client _client;
  final KeyValueStore _store;

  // Android emulator reaches the host at 10.0.2.2; Chrome/desktop use localhost. Override with --dart-define=API_BASE_URL=...
  String baseUrl = kDefaultApiUrl.isNotEmpty
      ? kDefaultApiUrl
      : (kIsWeb ? 'http://localhost:8000' : 'http://10.0.2.2:8000');
  String? localToken;
  FbSession? fbSession;
  FirebaseAuthRest? firebase;
  int unread = 0; // unread notification count (bell badge)
  Map<String, dynamic>? user;
  Map<String, dynamic> config = {
    'auth_mode': 'local',
    'local_enabled': true,
    'firebase_enabled': false,
  };
  bool needsProfile =
      false; // valid Firebase account but no CareChain profile yet
  bool get isSignedIn => user != null;
  bool get firebaseEnabled => config['firebase_enabled'] == true;
  bool get localEnabled => config['local_enabled'] != false;

  // ---------------------------------------------------------------- startup
  Future<void> load() async {
    baseUrl = await _store.read('baseUrl') ?? baseUrl;
    try {
      await loadConfig();
    } catch (_) {}
    final fbRefresh = await _store.read('fbRefresh');
    localToken = await _store.read('token');
    try {
      if (fbRefresh != null && firebase != null) {
        fbSession = await firebase!.refresh(fbRefresh);
        await _afterFirebaseSignIn();
      } else if (localToken != null) {
        user = Map<String, dynamic>.from(await get('/auth/me'));
      }
    } catch (_) {
      await _clearSession();
    }
    notifyListeners();
  }

  Future<void> loadConfig() async {
    final c = await get('/auth/config', auth: false);
    config = Map<String, dynamic>.from(c);
    final fb = config['firebase'];
    firebase =
        (config['firebase_enabled'] == true &&
            fb is Map &&
            (fb['api_key'] ?? '').toString().isNotEmpty)
        ? FirebaseAuthRest(fb['api_key'], client: _client)
        : null;
    notifyListeners();
  }

  Future<void> setBaseUrl(String url) async {
    baseUrl = url.trim().replaceAll(RegExp(r'/+$'), '');
    await _store.write('baseUrl', baseUrl);
    notifyListeners();
  }

  void updateUser(Map<String, dynamic> u) {
    user = u;
    notifyListeners();
  }

  // ------------------------------------------------------------------ http
  Future<Map<String, String>> _headers({
    bool auth = true,
    bool json = true,
  }) async {
    final h = <String, String>{if (json) 'Content-Type': 'application/json'};
    if (auth) {
      final t = await currentToken();
      if (t != null) h['Authorization'] = 'Bearer $t';
    }
    return h;
  }

  Future<Map<String, String>> authHeader() => _headers(json: false);

  /// Fresh bearer token: refreshes the Firebase ID token shortly before it expires.
  Future<String?> currentToken() async {
    if (fbSession != null && firebase != null) {
      if (fbSession!.nearExpiry) {
        try {
          fbSession = await firebase!.refresh(fbSession!.refreshToken);
          await _store.write('fbRefresh', fbSession!.refreshToken);
        } on FirebaseAuthException catch (e) {
          if (e.code == 'TOKEN_EXPIRED' ||
              e.code.startsWith('INVALID_REFRESH')) {
            await logout();
          }
          rethrow;
        }
      }
      return fbSession!.idToken;
    }
    return localToken;
  }

  Future<dynamic> _send(Future<http.Response> Function() call) async {
    http.Response r;
    try {
      r = await call().timeout(const Duration(seconds: 30));
    } on TimeoutException {
      throw ApiException(
        0,
        'The server did not answer in time. Check that it is running at $baseUrl.',
      );
    } on FirebaseAuthException catch (e) {
      throw ApiException(401, e.message);
    } catch (_) {
      throw ApiException(
        0,
        'Cannot reach the server at $baseUrl. Check it is running and the address is correct (Settings > Server address).',
      );
    }
    return _handle(r);
  }

  dynamic _handle(http.Response r) {
    if (r.statusCode >= 200 && r.statusCode < 300) {
      if (r.body.isEmpty) return null;
      return jsonDecode(utf8.decode(r.bodyBytes));
    }
    String msg = 'Request failed (${r.statusCode})';
    try {
      final d = jsonDecode(utf8.decode(r.bodyBytes));
      if (d is Map && d['detail'] != null) {
        msg = d['detail'] is String ? d['detail'] : d['detail'].toString();
      }
    } catch (_) {}
    if (r.statusCode == 401 && user != null) {
      scheduleMicrotask(logout); // token no longer valid
    }
    throw ApiException(r.statusCode, msg);
  }

  Future<dynamic> get(String path, {bool auth = true}) async {
    final h = await _headers(auth: auth);
    return _send(() => _client.get(Uri.parse('$baseUrl$path'), headers: h));
  }

  Future<dynamic> post(String path, [Map<String, dynamic>? body]) async {
    final h = await _headers();
    return _send(
      () => _client.post(
        Uri.parse('$baseUrl$path'),
        headers: h,
        body: jsonEncode(body ?? {}),
      ),
    );
  }

  Future<dynamic> patch(String path, Map<String, dynamic> body) async {
    final h = await _headers();
    return _send(
      () => _client.patch(
        Uri.parse('$baseUrl$path'),
        headers: h,
        body: jsonEncode(body),
      ),
    );
  }

  Future<dynamic> delete(String path) async {
    final h = await _headers();
    return _send(() => _client.delete(Uri.parse('$baseUrl$path'), headers: h));
  }

  /// Binary download with authentication (page previews). Works on web and mobile.
  Future<Uint8List> getBytes(String path) async {
    final h = await _headers(json: false);
    http.Response r;
    try {
      r = await _client
          .get(Uri.parse('$baseUrl$path'), headers: h)
          .timeout(const Duration(seconds: 30));
    } catch (_) {
      throw ApiException(0, 'Cannot reach the server.');
    }
    if (r.statusCode != 200)
      throw ApiException(r.statusCode, 'Preview not available');
    return r.bodyBytes;
  }

  /// Upload from memory bytes (works on Android and in Chrome; no dart:io).
  Future<Map<String, dynamic>> upload(Uint8List bytes, String filename) async {
    final h = await _headers(json: false);
    http.Response res;
    try {
      final req = http.MultipartRequest('POST', Uri.parse('$baseUrl/documents'))
        ..headers.addAll(h)
        ..files.add(
          http.MultipartFile.fromBytes('file', bytes, filename: filename),
        );
      final streamed = await _client
          .send(req)
          .timeout(const Duration(minutes: 2));
      res = await http.Response.fromStream(streamed);
    } on TimeoutException {
      throw ApiException(
        0,
        'Upload timed out. Try again on a faster connection.',
      );
    } catch (_) {
      throw ApiException(
        0,
        'Upload failed: cannot reach the server at $baseUrl.',
      );
    }
    return Map<String, dynamic>.from(_handle(res));
  }

  // ------------------------------------------------------------------ auth
  Future<void> loginLocal(String email, String password) async {
    final d = await post('/auth/login', {'email': email, 'password': password});
    await _setLocal(d);
  }

  Future<void> registerLocal(Map<String, dynamic> body) async {
    final d = await post('/auth/register', body);
    await _setLocal(d);
  }

  Future<void> _setLocal(dynamic d) async {
    fbSession = null;
    localToken = d['token'];
    user = Map<String, dynamic>.from(d['user']);
    needsProfile = false;
    await _store.write('token', localToken!);
    await _store.delete('fbRefresh');
    notifyListeners();
  }

  FirebaseAuthRest _fb() {
    final f = firebase;
    if (f == null)
      throw ApiException(
        0,
        'Firebase sign-in is not configured on the server.',
      );
    return f;
  }

  Future<void> loginFirebase(String email, String password) async {
    try {
      fbSession = await _fb().signIn(email, password);
    } on FirebaseAuthException catch (e) {
      throw ApiException(401, e.message);
    }
    await _afterFirebaseSignIn();
  }

  /// Creates the Firebase account, then the CareChain profile. If only the second step fails (e.g. network),
  /// the user stays signed in to Firebase and is asked to complete the profile - no duplicate account is created.
  Future<void> registerFirebase(
    String email,
    String password,
    Map<String, dynamic> profile,
  ) async {
    try {
      fbSession = await _fb().signUp(email, password);
    } on FirebaseAuthException catch (e) {
      throw ApiException(401, e.message);
    }
    await _store.write('fbRefresh', fbSession!.refreshToken);
    try {
      await completeProfile(profile);
    } on ApiException {
      needsProfile = true;
      notifyListeners();
      rethrow;
    }
    try {
      await _fb().sendVerifyEmail(fbSession!.idToken);
    } catch (_) {} // verification mail is best-effort
  }

  Future<void> _afterFirebaseSignIn() async {
    await _store.write('fbRefresh', fbSession!.refreshToken);
    await _store.delete('token');
    localToken = null;
    try {
      user = Map<String, dynamic>.from(await get('/auth/me'));
      needsProfile = false;
    } on ApiException catch (e) {
      if (e.status == 403 && e.message == 'profile_missing') {
        needsProfile = true;
        user = null;
      } else {
        await _clearSession();
        rethrow;
      }
    }
    notifyListeners();
  }

  Future<void> completeProfile(Map<String, dynamic> profile) async {
    final d = await post('/auth/firebase/register', profile);
    user = Map<String, dynamic>.from(d['user']);
    needsProfile = false;
    notifyListeners();
  }

  Future<void> sendPasswordReset(String email) async {
    try {
      await _fb().sendPasswordReset(email);
    } on FirebaseAuthException catch (e) {
      throw ApiException(400, e.message);
    }
  }

  Future<void> _clearSession() async {
    localToken = null;
    fbSession = null;
    user = null;
    needsProfile = false;
    unread = 0;
    await _store.delete('token');
    await _store.delete('fbRefresh');
  }

  Future<void> logout() async {
    await _clearSession();
    notifyListeners();
  }

  // -------------------------------------------------------- notifications
  /// Full list (also refreshes the badge). Throws ApiException on failure.
  Future<Map<String, dynamic>> fetchNotifications({
    bool unreadOnly = false,
  }) async {
    final d = Map<String, dynamic>.from(
      await get('/notifications${unreadOnly ? '?unread_only=true' : ''}'),
    );
    unread = (d['unread'] as num?)?.toInt() ?? 0;
    notifyListeners();
    return d;
  }

  /// Cheap poll used by the bell badge; never throws (offline = keep the old number).
  Future<void> refreshUnread() async {
    if (!isSignedIn) return;
    try {
      final d = await get('/notifications/unread-count');
      final n = (d['unread'] as num).toInt();
      if (n != unread) {
        unread = n;
        notifyListeners();
      }
    } catch (_) {}
  }

  Future<void> markNotificationRead(int id) async {
    final d = await post('/notifications/$id/read');
    unread = (d['unread'] as num).toInt();
    notifyListeners();
  }

  Future<void> markAllNotificationsRead() async {
    await post('/notifications/read-all');
    unread = 0;
    notifyListeners();
  }

  Future<void> deleteNotification(int id) async {
    await delete('/notifications/$id');
  }
}
