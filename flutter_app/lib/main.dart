import 'package:firebase_core/firebase_core.dart';
import 'firebase_options.dart';
import 'dart:async';

import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import 'api.dart';
import 'l10n.dart';
import 'screens.dart';

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();

  await Firebase.initializeApp(
    options: DefaultFirebaseOptions.currentPlatform,
  );

  runApp(
    ChangeNotifierProvider(
      create: (_) => Api()..load(),
      child: const CareChainApp(),
    ),
  );
}

class CareChainApp extends StatelessWidget {
  const CareChainApp({super.key});
  @override
  Widget build(BuildContext context) {
    final api = context.watch<Api>();
    final lang = (api.user?['language'] as String?) ?? 'en';
    return MaterialApp(
      title: 'CareChain AI',
      debugShowCheckedModeBanner: false,
      theme: ThemeData(
        colorSchemeSeed: const Color(0xFFB71C1C), // medical red
        useMaterial3: true,
      ),
      builder: (c, child) => Directionality(
        textDirection: lang == 'ur' ? TextDirection.rtl : TextDirection.ltr,
        child: child!,
      ),
      home: api.isSignedIn
          ? const HomeScreen()
          : (api.needsProfile
                ? const CompleteProfileScreen()
                : const AuthScreen()),
    );
  }
}

/// Profile fields shared by registration and "complete profile".
class _ProfileFields {
  final name = TextEditingController();
  final dob = TextEditingController();
  String sex = 'female';
  String lang = 'en';
  void dispose() {
    name.dispose();
    dob.dispose();
  }

  Map<String, dynamic> toJson() => {
    'full_name': name.text.trim(),
    'role': 'patient',
    'language': lang,
    'sex': sex,
    if (dob.text.trim().isNotEmpty) 'date_of_birth': dob.text.trim(),
  };
}

class AuthScreen extends StatefulWidget {
  const AuthScreen({super.key});
  @override
  State<AuthScreen> createState() => _AuthScreenState();
}

class _AuthScreenState extends State<AuthScreen> {
  final email = TextEditingController(), password = TextEditingController();
  final profile = _ProfileFields();
  bool registering = false, busy = false, usePassword = false;
  String? error, info;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) async {
      try {
        await context.read<Api>().loadConfig();
      } catch (e) {
        if (mounted) setState(() => error = e.toString());
      }
    });
  }

  @override
  void dispose() {
    email.dispose();
    password.dispose();
    profile.dispose();
    super.dispose();
  }

  bool _firebaseMode(Api api) =>
      api.firebaseEnabled && (!usePassword || !api.localEnabled);

  Future<void> submit() async {
    final api = context.read<Api>();
    setState(() {
      busy = true;
      error = null;
      info = null;
    });
    try {
      final fb = _firebaseMode(api);
      if (registering) {
        if (password.text.length < 10)
          throw ApiException(422, 'Password must be at least 10 characters.');
        if (profile.name.text.trim().length < 2)
          throw ApiException(422, 'Please enter your full name.');
        if (fb) {
          await api.registerFirebase(
            email.text.trim(),
            password.text,
            profile.toJson(),
          );
        } else {
          await api.registerLocal({
            'email': email.text.trim(),
            'password': password.text,
            ...profile.toJson(),
          });
        }
      } else {
        if (fb) {
          await api.loginFirebase(email.text.trim(), password.text);
        } else {
          await api.loginLocal(email.text.trim(), password.text);
        }
      }
    } catch (e) {
      if (mounted) setState(() => error = e.toString());
    } finally {
      if (mounted) setState(() => busy = false);
    }
  }

  Future<void> reset() async {
    final api = context.read<Api>();
    if (email.text.trim().isEmpty) {
      setState(() => error = 'Enter your e-mail first.');
      return;
    }
    try {
      await api.sendPasswordReset(email.text.trim());
      if (mounted) setState(() => info = tr(profile.lang, 'resetSent'));
    } catch (e) {
      if (mounted) setState(() => error = e.toString());
    }
  }

  @override
  Widget build(BuildContext context) {
    final api = context.watch<Api>();
    String t(String k) => tr(profile.lang, k);
    final fb = _firebaseMode(api);
    return Scaffold(
      appBar: AppBar(title: Text(t('app'))),
      body: SingleChildScrollView(
        padding: const EdgeInsets.all(20),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            if (registering)
              TextField(
                controller: profile.name,
                decoration: InputDecoration(labelText: t('name')),
              ),
            TextField(
              controller: email,
              keyboardType: TextInputType.emailAddress,
              decoration: InputDecoration(labelText: t('email')),
            ),
            TextField(
              controller: password,
              obscureText: true,
              onSubmitted: (_) => submit(),
              decoration: InputDecoration(labelText: t('password')),
            ),
            if (registering) ...[
              TextField(
                controller: profile.dob,
                decoration: InputDecoration(labelText: t('dob')),
              ),
              const SizedBox(height: 8),
              SegmentedButton<String>(
                segments: [
                  ButtonSegment(value: 'female', label: Text(t('female'))),
                  ButtonSegment(value: 'male', label: Text(t('male'))),
                ],
                selected: {profile.sex},
                onSelectionChanged: (s) =>
                    setState(() => profile.sex = s.first),
              ),
            ],
            const SizedBox(height: 8),
            SegmentedButton<String>(
              segments: const [
                ButtonSegment(value: 'en', label: Text('English')),
                ButtonSegment(value: 'ur', label: Text('اردو')),
              ],
              selected: {profile.lang},
              onSelectionChanged: (s) => setState(() => profile.lang = s.first),
            ),
            if (error != null)
              Padding(
                padding: const EdgeInsets.only(top: 12),
                child: Text(error!, style: const TextStyle(color: Colors.red)),
              ),
            if (info != null)
              Padding(
                padding: const EdgeInsets.only(top: 12),
                child: Text(info!, style: const TextStyle(color: Colors.green)),
              ),
            const SizedBox(height: 16),
            FilledButton(
              onPressed: busy ? null : submit,
              child: busy
                  ? const SizedBox(
                      height: 18,
                      width: 18,
                      child: CircularProgressIndicator(strokeWidth: 2),
                    )
                  : Text(registering ? t('register') : t('login')),
            ),
            TextButton(
              onPressed: () => setState(() => registering = !registering),
              child: Text(registering ? t('login') : t('register')),
            ),
            if (fb && !registering)
              TextButton(onPressed: reset, child: Text(t('forgot'))),
            if (api.firebaseEnabled && api.localEnabled)
              TextButton(
                onPressed: () => setState(() => usePassword = !usePassword),
                child: Text(
                  usePassword ? t('firebaseMode') : t('passwordMode'),
                ),
              ),
            const Divider(),
            Text(
              fb ? 'Firebase sign-in' : 'Server password sign-in',
              textAlign: TextAlign.center,
              style: const TextStyle(fontSize: 12, color: Colors.black54),
            ),
            TextButton(
              onPressed: () => showServerDialog(context),
              child: Text('${t('server')}: ${api.baseUrl}'),
            ),
          ],
        ),
      ),
    );
  }
}

/// Shown when a Firebase account exists but the CareChain profile was never created (e.g. network failed mid-registration).
class CompleteProfileScreen extends StatefulWidget {
  const CompleteProfileScreen({super.key});
  @override
  State<CompleteProfileScreen> createState() => _CompleteProfileScreenState();
}

class _CompleteProfileScreenState extends State<CompleteProfileScreen> {
  final profile = _ProfileFields();
  bool busy = false;
  String? error;

  @override
  void dispose() {
    profile.dispose();
    super.dispose();
  }

  Future<void> submit() async {
    final api = context.read<Api>();
    if (profile.name.text.trim().length < 2) {
      setState(() => error = 'Please enter your full name.');
      return;
    }
    setState(() {
      busy = true;
      error = null;
    });
    try {
      await api.completeProfile(profile.toJson());
    } catch (e) {
      if (mounted) setState(() => error = e.toString());
    } finally {
      if (mounted) setState(() => busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final api = context.read<Api>();
    String t(String k) => tr(profile.lang, k);
    return Scaffold(
      appBar: AppBar(
        title: Text(t('completeProfile')),
        actions: [
          IconButton(icon: const Icon(Icons.logout), onPressed: api.logout),
        ],
      ),
      body: SingleChildScrollView(
        padding: const EdgeInsets.all(20),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            TextField(
              controller: profile.name,
              decoration: InputDecoration(labelText: t('name')),
            ),
            TextField(
              controller: profile.dob,
              decoration: InputDecoration(labelText: t('dob')),
            ),
            const SizedBox(height: 8),
            SegmentedButton<String>(
              segments: [
                ButtonSegment(value: 'female', label: Text(t('female'))),
                ButtonSegment(value: 'male', label: Text(t('male'))),
              ],
              selected: {profile.sex},
              onSelectionChanged: (s) => setState(() => profile.sex = s.first),
            ),
            if (error != null)
              Padding(
                padding: const EdgeInsets.only(top: 12),
                child: Text(error!, style: const TextStyle(color: Colors.red)),
              ),
            const SizedBox(height: 16),
            FilledButton(
              onPressed: busy ? null : submit,
              child: Text(t('continueBtn')),
            ),
          ],
        ),
      ),
    );
  }
}

class HomeScreen extends StatefulWidget {
  const HomeScreen({super.key});
  @override
  State<HomeScreen> createState() => _HomeScreenState();
}

class _HomeScreenState extends State<HomeScreen> {
  int idx = 0;
  Timer? _poll;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) context.read<Api>().refreshUnread();
    });
    // notifications are delivered by polling (no push service needed, free)
    _poll = Timer.periodic(const Duration(seconds: 30), (_) {
      if (mounted) context.read<Api>().refreshUnread();
    });
  }

  @override
  void dispose() {
    _poll?.cancel();
    super.dispose();
  }

  Future<void> _openNotifications() async {
    final tab = await Navigator.push<int?>(
      context,
      MaterialPageRoute(builder: (_) => const NotificationsScreen()),
    );
    if (!mounted) return;
    context.read<Api>().refreshUnread();
    if (tab != null) setState(() => idx = tab);
  }

  @override
  Widget build(BuildContext context) {
    final api = context.watch<Api>();
    final lang = (api.user?['language'] as String?) ?? 'en';
    String t(String k) => tr(lang, k);
    if (api.user?['role'] != 'patient') {
      return Scaffold(
        appBar: AppBar(
          title: Text(t('app')),
          actions: [
            IconButton(icon: const Icon(Icons.logout), onPressed: api.logout),
          ],
        ),
        body: const Center(
          child: Padding(
            padding: EdgeInsets.all(24),
            child: Text(
              'The mobile app is for patients. Providers and administrators use the web dashboard (web_dashboard/).',
              textAlign: TextAlign.center,
            ),
          ),
        ),
      );
    }
    final pages = <Widget>[
      const DocumentsScreen(),
      const TimelineScreen(),
      const ChainScreen(),
      const CompareScreen(),
      const AskScreen(),
      const AccessScreen(),
      const SettingsScreen(),
    ];
    final titles = [
      'records',
      'timeline',
      'chain',
      'compare',
      'ask',
      'access',
      'settings',
    ];
    return Scaffold(
      appBar: AppBar(
        title: Text(t(titles[idx])),
        actions: [NotificationBell(onPressed: _openNotifications)],
      ),
      body: pages[idx],
      bottomNavigationBar: NavigationBar(
        selectedIndex: idx,
        onDestinationSelected: (i) => setState(() => idx = i),
        labelBehavior: NavigationDestinationLabelBehavior.alwaysShow,
        destinations: [
          NavigationDestination(
            icon: const Icon(Icons.folder_open),
            label: t('records'),
          ),
          NavigationDestination(
            icon: const Icon(Icons.timeline),
            label: t('timeline'),
          ),
          NavigationDestination(
            icon: const Icon(Icons.account_tree),
            label: t('chain'),
          ),
          NavigationDestination(
            icon: const Icon(Icons.compare_arrows),
            label: t('compare'),
          ),
          NavigationDestination(
            icon: const Icon(Icons.chat_bubble_outline),
            label: t('ask'),
          ),
          NavigationDestination(
            icon: const Icon(Icons.lock_open),
            label: t('access'),
          ),
          NavigationDestination(
            icon: const Icon(Icons.settings),
            label: t('settings'),
          ),
        ],
      ),
    );
  }
}
