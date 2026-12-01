import 'dart:async';
import 'dart:convert';

import 'package:http/http.dart' as http;

/// Firebase Authentication through the public Identity Toolkit REST API.
///
/// No Firebase SDK/plugin and no service account is needed (free Spark plan). The web API key is a PUBLIC
/// client identifier (restrict it in the Google Cloud console); it is delivered by the backend (/auth/config),
/// not hard-coded in the app.
class FirebaseAuthException implements Exception {
  final String code;
  final String message;
  FirebaseAuthException(this.code, this.message);
  @override
  String toString() => message;
}

class FbSession {
  final String idToken;
  final String refreshToken;
  final DateTime expiresAt;
  final String uid;
  FbSession(this.idToken, this.refreshToken, this.expiresAt, this.uid);
  bool get nearExpiry =>
      DateTime.now().isAfter(expiresAt.subtract(const Duration(minutes: 2)));
}

String friendlyFirebaseError(String code) {
  final c = code.split(' ').first;
  switch (c) {
    case 'EMAIL_EXISTS':
      return 'An account with this e-mail already exists. Try signing in.';
    case 'INVALID_LOGIN_CREDENTIALS':
    case 'INVALID_PASSWORD':
    case 'EMAIL_NOT_FOUND':
      return 'Incorrect e-mail or password.';
    case 'WEAK_PASSWORD':
      return 'Password is too weak.';
    case 'INVALID_EMAIL':
      return 'That e-mail address is not valid.';
    case 'USER_DISABLED':
      return 'This account has been disabled.';
    case 'TOO_MANY_ATTEMPTS_TRY_LATER':
      return 'Too many attempts. Please wait a few minutes and try again.';
    case 'OPERATION_NOT_ALLOWED':
      return 'E-mail/password sign-in is not enabled in the Firebase console (Authentication > Sign-in method).';
    case 'API_KEY_INVALID':
    case 'API key not valid. Please pass a valid API key.':
      return 'The Firebase web API key on the server is invalid.';
    case 'TOKEN_EXPIRED':
    case 'INVALID_REFRESH_TOKEN':
      return 'Your session expired. Please sign in again.';
    default:
      return 'Sign-in failed ($c).';
  }
}

class FirebaseAuthRest {
  final String apiKey;
  final http.Client _client;
  FirebaseAuthRest(this.apiKey, {http.Client? client})
    : _client = client ?? http.Client();

  static const _accounts = 'https://identitytoolkit.googleapis.com/v1/accounts';
  static const _token = 'https://securetoken.googleapis.com/v1/token';

  Future<Map<String, dynamic>> _post(
    String url,
    Object body, {
    bool form = false,
  }) async {
    http.Response r;
    try {
      r = await _client
          .post(
            Uri.parse('$url?key=$apiKey'),
            headers: {
              'Content-Type': form
                  ? 'application/x-www-form-urlencoded'
                  : 'application/json',
            },
            body: form ? body : jsonEncode(body),
          )
          .timeout(const Duration(seconds: 20));
    } on TimeoutException {
      throw FirebaseAuthException(
        'TIMEOUT',
        'Could not reach Firebase (timeout). Check your internet connection.',
      );
    } catch (_) {
      throw FirebaseAuthException(
        'NETWORK',
        'Could not reach Firebase. Check your internet connection.',
      );
    }
    Map<String, dynamic> data = {};
    try {
      data = jsonDecode(r.body) as Map<String, dynamic>;
    } catch (_) {}
    if (r.statusCode != 200) {
      final msg =
          (data['error'] is Map ? data['error']['message'] : null) ?? 'UNKNOWN';
      throw FirebaseAuthException(
        msg.toString(),
        friendlyFirebaseError(msg.toString()),
      );
    }
    return data;
  }

  FbSession _session(Map<String, dynamic> d) {
    final secs =
        int.tryParse('${d['expiresIn'] ?? d['expires_in'] ?? 3600}') ?? 3600;
    return FbSession(
      (d['idToken'] ?? d['id_token']) as String,
      (d['refreshToken'] ?? d['refresh_token']) as String,
      DateTime.now().add(Duration(seconds: secs)),
      (d['localId'] ?? d['user_id'] ?? '') as String,
    );
  }

  Future<FbSession> signIn(String email, String password) async => _session(
    await _post('$_accounts:signInWithPassword', {
      'email': email,
      'password': password,
      'returnSecureToken': true,
    }),
  );

  Future<FbSession> signUp(String email, String password) async => _session(
    await _post('$_accounts:signUp', {
      'email': email,
      'password': password,
      'returnSecureToken': true,
    }),
  );

  Future<FbSession> refresh(String refreshToken) async => _session(
    await _post(
      _token,
      'grant_type=refresh_token&refresh_token=${Uri.encodeQueryComponent(refreshToken)}',
      form: true,
    ),
  );

  Future<void> sendPasswordReset(String email) async {
    await _post('$_accounts:sendOobCode', {
      'requestType': 'PASSWORD_RESET',
      'email': email,
    });
  }

  Future<void> sendVerifyEmail(String idToken) async {
    await _post('$_accounts:sendOobCode', {
      'requestType': 'VERIFY_EMAIL',
      'idToken': idToken,
    });
  }
}
