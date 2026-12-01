import 'dart:async';
import 'dart:typed_data';

import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';
import 'package:image_picker/image_picker.dart';
import 'package:provider/provider.dart';

import 'api.dart';
import 'l10n.dart';

String lang(BuildContext c) =>
    (c.read<Api>().user?['language'] as String?) ?? 'en';
String t(BuildContext c, String k) => tr(lang(c), k);

Color levelColor(String? l) =>
    l == 'high' ? Colors.green : (l == 'medium' ? Colors.orange : Colors.red);
Color statusColor(String? s) =>
    s == 'LOW' ? Colors.blue : (s == 'HIGH' ? Colors.red : Colors.green);

void snack(BuildContext c, String m) =>
    ScaffoldMessenger.of(c).showSnackBar(SnackBar(content: Text(m)));

/// Generic async list loader used by several screens.
class Loader<T> extends StatefulWidget {
  final Future<T> Function() load;
  final Widget Function(BuildContext, T, Future<void> Function()) builder;
  const Loader({super.key, required this.load, required this.builder});
  @override
  State<Loader<T>> createState() => _LoaderState<T>();
}

class _LoaderState<T> extends State<Loader<T>> {
  T? data;
  String? error;
  bool loading = true;
  @override
  void initState() {
    super.initState();
    reload();
  }

  Future<void> reload() async {
    setState(() => loading = true);
    try {
      data = await widget.load();
      error = null;
    } catch (e) {
      error = e.toString();
    }
    if (mounted) setState(() => loading = false);
  }

  @override
  Widget build(BuildContext context) {
    if (loading && data == null)
      return const Center(child: CircularProgressIndicator());
    if (error != null && data == null) {
      return Center(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Text(error!),
            TextButton(onPressed: reload, child: const Text('Retry')),
          ],
        ),
      );
    }
    return widget.builder(context, data as T, reload);
  }
}

// ------------------------------------------------------------------ documents
class DocumentsScreen extends StatelessWidget {
  const DocumentsScreen({super.key});

  Future<void> _upload(
    BuildContext context,
    Future<(Uint8List, String)?> pick,
    Future<void> Function() reload,
  ) async {
    final api = context.read<Api>();
    final messenger = ScaffoldMessenger.of(context);
    try {
      final f = await pick;
      if (f == null) return;
      final d = await api.upload(f.$1, f.$2);
      messenger.showSnackBar(
        const SnackBar(content: Text('Uploaded. Processing...')),
      );
      await reload();
      // poll until OCR finished (max ~3 minutes)
      for (var i = 0; i < 60; i++) {
        await Future.delayed(const Duration(seconds: 3));
        final cur = await api.get('/documents/${d['id']}');
        if (cur['status'] != 'processing') break;
      }
      await reload();
    } catch (e) {
      messenger.showSnackBar(SnackBar(content: Text(e.toString())));
    }
  }

  @override
  Widget build(BuildContext context) {
    final api = context.read<Api>();
    return Loader<List<dynamic>>(
      load: () async => (await api.get('/documents')) as List<dynamic>,
      builder: (ctx, docs, reload) => Scaffold(
        floatingActionButton: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            FloatingActionButton.small(
              heroTag: 'cam',
              tooltip: t(ctx, 'camera'),
              onPressed: () => _upload(ctx, () async {
                final x = await ImagePicker().pickImage(
                  source: ImageSource.camera,
                  imageQuality: 95,
                );
                if (x == null) return null;
                return (
                  await x.readAsBytes(),
                  x.name.isEmpty ? 'photo.jpg' : x.name,
                );
              }(), reload),
              child: const Icon(Icons.photo_camera),
            ),
            const SizedBox(height: 8),
            FloatingActionButton(
              heroTag: 'file',
              tooltip: t(ctx, 'file'),
              onPressed: () => _upload(ctx, () async {
                final r = await FilePicker.pickFiles(
                  type: FileType.custom,
                  allowedExtensions: [
                    'pdf',
                    'jpg',
                    'jpeg',
                    'png',
                    'docx',
                    'tif',
                    'tiff',
                  ],
                  withData: true,
                );
                final f = r?.files.single;
                if (f == null || f.bytes == null) return null;
                return (f.bytes!, f.name);
              }(), reload),
              child: const Icon(Icons.upload_file),
            ),
          ],
        ),
        body: RefreshIndicator(
          onRefresh: reload,
          child: docs.isEmpty
              ? ListView(
                  children: [
                    Padding(
                      padding: const EdgeInsets.all(40),
                      child: Center(child: Text(t(ctx, 'noData'))),
                    ),
                  ],
                )
              : ListView(
                  children: [
                    Card(
                      margin: const EdgeInsets.all(12),
                      child: ListTile(
                        leading: const Icon(Icons.badge),
                        title: Text(t(ctx, 'patientId')),
                        subtitle: SelectableText(
                          api.user?['patient']?['patient_id'] ?? '',
                          style: const TextStyle(
                            fontSize: 18,
                            fontWeight: FontWeight.bold,
                          ),
                        ),
                      ),
                    ),
                    for (final d in docs)
                      ListTile(
                        leading: Icon(
                          d['status'] == 'reviewed'
                              ? Icons.verified
                              : (d['status'] == 'failed'
                                    ? Icons.error
                                    : Icons.pending_actions),
                          color: d['status'] == 'reviewed'
                              ? Colors.green
                              : (d['status'] == 'failed'
                                    ? Colors.red
                                    : Colors.orange),
                        ),
                        title: Text(d['filename']),
                        subtitle: Text(
                          '${d['doc_type'] ?? 'processing'} • ${d['status']} • ${d['page_count']} p',
                        ),
                        onTap: () async {
                          await Navigator.push(
                            ctx,
                            MaterialPageRoute(
                              builder: (_) => DocumentDetailScreen(id: d['id']),
                            ),
                          );
                          reload();
                        },
                      ),
                    const SizedBox(height: 120),
                  ],
                ),
        ),
      ),
    );
  }
}

class DocumentDetailScreen extends StatelessWidget {
  final int id;
  const DocumentDetailScreen({super.key, required this.id});
  @override
  Widget build(BuildContext context) {
    final api = context.read<Api>();
    return DefaultTabController(
      length: 3,
      child: Scaffold(
        appBar: AppBar(
          title: Text(t(context, 'review')),
          bottom: TabBar(
            tabs: [
              Tab(text: t(context, 'fields')),
              Tab(text: t(context, 'extracted')),
              Tab(text: t(context, 'original')),
            ],
          ),
        ),
        body: Loader<Map<String, dynamic>>(
          load: () async =>
              Map<String, dynamic>.from(await api.get('/documents/$id')),
          builder: (ctx, d, reload) => TabBarView(
            children: [
              _FieldsTab(doc: d, reload: reload),
              _TextTab(id: id),
              _OriginalTab(doc: d),
            ],
          ),
        ),
      ),
    );
  }
}

class _FieldsTab extends StatelessWidget {
  final Map<String, dynamic> doc;
  final Future<void> Function() reload;
  const _FieldsTab({required this.doc, required this.reload});

  Future<void> _act(
    BuildContext c,
    int fid,
    String action, [
    Map<String, dynamic>? data,
  ]) async {
    try {
      await c.read<Api>().patch('/fields/$fid', {
        'action': action,
        'data': data ?? {},
      });
      await reload();
    } catch (e) {
      if (c.mounted) snack(c, e.toString());
    }
  }

  Future<void> _edit(BuildContext c, Map f) async {
    final d = f['data'] as Map;
    final value = TextEditingController(
      text: '${d['value'] ?? d['value_raw'] ?? ''}',
    );
    final unit = TextEditingController(text: '${d['unit'] ?? ''}');
    final lo = TextEditingController(text: '${d['ref_low'] ?? ''}');
    final hi = TextEditingController(text: '${d['ref_high'] ?? ''}');
    await showDialog(
      context: c,
      builder: (_) => AlertDialog(
        title: Text(d['name'] ?? ''),
        content: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            TextField(
              controller: value,
              keyboardType: const TextInputType.numberWithOptions(
                decimal: true,
              ),
              decoration: const InputDecoration(labelText: 'Value'),
            ),
            TextField(
              controller: unit,
              decoration: const InputDecoration(labelText: 'Unit'),
            ),
            Row(
              children: [
                Expanded(
                  child: TextField(
                    controller: lo,
                    decoration: const InputDecoration(labelText: 'Range low'),
                  ),
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: TextField(
                    controller: hi,
                    decoration: const InputDecoration(labelText: 'Range high'),
                  ),
                ),
              ],
            ),
          ],
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(c),
            child: const Text('Cancel'),
          ),
          FilledButton(
            onPressed: () {
              Navigator.pop(c);
              _act(c, f['id'], 'edit', {
                'value': double.tryParse(value.text),
                'unit': unit.text.isEmpty ? null : unit.text,
                'ref_low': double.tryParse(lo.text),
                'ref_high': double.tryParse(hi.text),
              });
            },
            child: Text(t(c, 'edit')),
          ),
        ],
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final fields = (doc['fields'] as List).cast<Map>();
    final warnings = (doc['warnings'] as List).cast<String>();
    return ListView(
      padding: const EdgeInsets.all(8),
      children: [
        if ((doc['errors'] as List).isNotEmpty) ...[
          for (final e in doc['errors'])
            Card(
              color: Colors.red.shade50,
              child: ListTile(
                leading: const Icon(Icons.error),
                title: Text('$e'),
              ),
            ),
        ],
        for (final w in warnings)
          Card(
            color: Colors.amber.shade50,
            child: ListTile(
              dense: true,
              leading: const Icon(Icons.warning_amber),
              title: Text(w),
            ),
          ),
        Padding(
          padding: const EdgeInsets.all(8),
          child: Text(
            t(context, 'verifyHint'),
            style: const TextStyle(fontStyle: FontStyle.italic),
          ),
        ),
        Wrap(
          spacing: 8,
          children: [
            FilledButton.tonal(
              onPressed: () async {
                try {
                  final r = await context.read<Api>().post(
                    '/documents/${doc['id']}/confirm-high-confidence',
                  );
                  if (context.mounted)
                    snack(context, 'Confirmed ${r['confirmed']}');
                  await reload();
                } catch (e) {
                  if (context.mounted) snack(context, e.toString());
                }
              },
              child: Text(t(context, 'confirmHigh')),
            ),
          ],
        ),
        for (final f in fields)
          _FieldCard(
            f: f,
            onAccept: () => _act(context, f['id'], 'accept'),
            onReject: () => _act(context, f['id'], 'reject'),
            onEdit: () => _edit(context, f),
          ),
      ],
    );
  }
}

class _FieldCard extends StatelessWidget {
  final Map f;
  final VoidCallback onAccept, onReject, onEdit;
  const _FieldCard({
    required this.f,
    required this.onAccept,
    required this.onReject,
    required this.onEdit,
  });
  @override
  Widget build(BuildContext context) {
    final d = f['data'] as Map;
    final isLab = f['kind'] == 'lab';
    final title = isLab
        ? '${d['name']}'
        : (d['name'] ?? d['raw'] ?? d['text'] ?? f['kind']).toString();
    final sub = isLab
        ? '${d['value_raw']} ${d['unit'] ?? ''}   (ref ${d['ref_low'] ?? '?'} - ${d['ref_high'] ?? '?'})   ${d['status']}${d['critical'] == true ? '  ⚠ CRITICAL' : ''}'
        : (d['raw'] ?? d['text'] ?? '').toString();
    final issues = isLab ? (d['issues'] as List).cast<String>() : <String>[];
    final status = f['review_status'] as String;
    return Card(
      shape: RoundedRectangleBorder(
        side: BorderSide(color: levelColor(f['confidence_level']), width: 2),
        borderRadius: BorderRadius.circular(8),
      ),
      child: Padding(
        padding: const EdgeInsets.all(10),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                Expanded(
                  child: Text(
                    title,
                    style: const TextStyle(
                      fontWeight: FontWeight.bold,
                      fontSize: 16,
                    ),
                  ),
                ),
                Chip(
                  label: Text(
                    '${f['confidence_level']} ${(f['confidence'] * 100).round()}%',
                  ),
                  backgroundColor: levelColor(f['confidence_level'])
                      .withValues(alpha: .15),
                ),
              ],
            ),
            Text(
              sub,
              style: TextStyle(
                color: isLab ? statusColor(d['status']) : null,
                fontWeight: FontWeight.w600,
              ),
            ),
            for (final i in issues)
              Text(
                '• $i',
                style: const TextStyle(fontSize: 12, color: Colors.deepOrange),
              ),
            if ((d['alternatives'] as List?)?.isNotEmpty ?? false)
              Text(
                'Other reading(s): ${d['alternatives']}',
                style: const TextStyle(fontSize: 12, color: Colors.red),
              ),
            const SizedBox(height: 6),
            if (status == 'pending')
              Wrap(
                spacing: 8,
                children: [
                  FilledButton(
                    onPressed: onAccept,
                    child: Text(t(context, 'accept')),
                  ),
                  OutlinedButton(
                    onPressed: onEdit,
                    child: Text(t(context, 'edit')),
                  ),
                  TextButton(
                    onPressed: onReject,
                    child: Text(t(context, 'reject')),
                  ),
                ],
              )
            else
              Row(
                children: [
                  Icon(
                    status == 'rejected' ? Icons.cancel : Icons.check_circle,
                    color: status == 'rejected' ? Colors.grey : Colors.green,
                    size: 18,
                  ),
                  const SizedBox(width: 4),
                  Text(status),
                  const Spacer(),
                  TextButton(
                    onPressed: onEdit,
                    child: Text(t(context, 'edit')),
                  ),
                ],
              ),
          ],
        ),
      ),
    );
  }
}

class _TextTab extends StatelessWidget {
  final int id;
  const _TextTab({required this.id});
  @override
  Widget build(BuildContext context) {
    final api = context.read<Api>();
    return Loader<List<dynamic>>(
      load: () async =>
          (await api.get('/documents/$id/pages')) as List<dynamic>,
      builder: (ctx, pages, _) => ListView(
        padding: const EdgeInsets.all(12),
        children: [
          for (final p in pages) ...[
            Text(
              'Page ${p['page_no']} • ${p['method']} • confidence ${(p['confidence'] * 100).round()}%',
              style: const TextStyle(fontWeight: FontWeight.bold),
            ),
            for (final w in (p['warnings'] as List))
              Text('⚠ $w', style: const TextStyle(color: Colors.deepOrange)),
            SelectableText(
              p['text'],
              style: const TextStyle(fontFamily: 'monospace', fontSize: 12),
            ),
            const Divider(),
          ],
        ],
      ),
    );
  }
}

class _OriginalTab extends StatelessWidget {
  final Map<String, dynamic> doc;
  const _OriginalTab({required this.doc});
  @override
  Widget build(BuildContext context) {
    final api = context.read<Api>();
    return ListView(
      children: [
        for (var i = 1; i <= (doc['page_count'] as int); i++)
          Padding(
            padding: const EdgeInsets.all(8),
            child: FutureBuilder<Uint8List>(
              future: api.getBytes('/documents/${doc['id']}/pages/$i/image'),
              builder: (c, snap) {
                if (snap.connectionState != ConnectionState.done)
                  return const Center(child: CircularProgressIndicator());
                if (snap.hasError) return const Text('Preview not available');
                return InteractiveViewer(child: Image.memory(snap.data!));
              },
            ),
          ),
      ],
    );
  }
}

// ----------------------------------------------------------------- timeline
IconData eventIcon(String type) =>
    {
      'consultation': Icons.medical_services,
      'test_order': Icons.assignment,
      'lab_report': Icons.science,
      'prescription': Icons.medication,
      'follow_up': Icons.event,
    }[type] ??
    Icons.circle;

class TimelineScreen extends StatelessWidget {
  const TimelineScreen({super.key});
  @override
  Widget build(BuildContext context) {
    final api = context.read<Api>();
    return Loader<List<dynamic>>(
      load: () async => (await api.get('/timeline')) as List<dynamic>,
      builder: (ctx, ev, reload) => RefreshIndicator(
        onRefresh: reload,
        child: ev.isEmpty
            ? ListView(
                children: [
                  Padding(
                    padding: const EdgeInsets.all(40),
                    child: Center(child: Text(t(ctx, 'noData'))),
                  ),
                ],
              )
            : ListView(
                children: [
                  for (final e in ev)
                    ListTile(
                      leading: Icon(eventIcon(e['type'])),
                      title: Text(e['title']),
                      subtitle: Text(
                        '${e['date'] ?? 'undated'} • ${e['type']}',
                      ),
                    ),
                ],
              ),
      ),
    );
  }
}

class ChainScreen extends StatelessWidget {
  const ChainScreen({super.key});
  @override
  Widget build(BuildContext context) {
    final api = context.read<Api>();
    return Loader<List<dynamic>>(
      load: () async => [await api.get('/chain'), await api.get('/findings')],
      builder: (ctx, data, reload) {
        final ch = data[0] as Map,
            findings = (data[1] as List)
                .where((f) => f['status'] == 'open')
                .toList();
        final ev = {for (final e in ch['events']) e['id']: e};
        return RefreshIndicator(
          onRefresh: reload,
          child: ListView(
            padding: const EdgeInsets.all(8),
            children: [
              if (findings.isNotEmpty)
                Text(
                  t(ctx, 'findings'),
                  style: const TextStyle(
                    fontWeight: FontWeight.bold,
                    fontSize: 16,
                  ),
                ),
              for (final f in findings)
                Card(
                  color: Colors.amber.shade50,
                  child: ListTile(
                    title: Text(f['message']),
                    trailing: IconButton(
                      icon: const Icon(Icons.close),
                      onPressed: () async {
                        await api.patch('/findings/${f['id']}', {
                          'status': 'dismissed',
                        });
                        reload();
                      },
                    ),
                  ),
                ),
              const Divider(),
              for (final l in ch['links'])
                Card(
                  child: ListTile(
                    title: Text(
                      '${ev[l['from']]?['title']}  →  ${ev[l['to']]?['title']}',
                    ),
                    subtitle: Text(
                      '${l['relation']} • ${l['basis'] ?? ''} • ${l['status']}',
                    ),
                    trailing: l['status'] == 'proposed'
                        ? Row(
                            mainAxisSize: MainAxisSize.min,
                            children: [
                              IconButton(
                                icon: const Icon(
                                  Icons.check,
                                  color: Colors.green,
                                ),
                                onPressed: () async {
                                  await api.patch('/links/${l['id']}', {
                                    'status': 'confirmed',
                                  });
                                  reload();
                                },
                              ),
                              IconButton(
                                icon: const Icon(
                                  Icons.close,
                                  color: Colors.red,
                                ),
                                onPressed: () async {
                                  await api.patch('/links/${l['id']}', {
                                    'status': 'rejected',
                                  });
                                  reload();
                                },
                              ),
                            ],
                          )
                        : null,
                  ),
                ),
            ],
          ),
        );
      },
    );
  }
}

// ------------------------------------------------------------------ compare
class CompareScreen extends StatelessWidget {
  const CompareScreen({super.key});
  @override
  Widget build(BuildContext context) {
    final api = context.read<Api>();
    return Loader<List<dynamic>>(
      load: () async => (await api.get('/labs/compare')) as List<dynamic>,
      builder: (ctx, items, reload) => RefreshIndicator(
        onRefresh: reload,
        child: items.isEmpty
            ? ListView(
                children: [
                  Padding(
                    padding: const EdgeInsets.all(40),
                    child: Center(child: Text(t(ctx, 'noData'))),
                  ),
                ],
              )
            : ListView(
                children: [
                  for (final it in items)
                    Card(
                      child: ListTile(
                        title: Text(it['name']),
                        subtitle: Text(
                          it['previous'] == null
                              ? 'Latest: ${it['latest']['value']} ${it['latest']['unit'] ?? ''} (${it['latest']['date']})'
                              : '${it['previous']['value']} → ${it['latest']['value']} ${it['latest']['unit'] ?? ''}   '
                                    '${it['change']?['absolute'] != null ? '(${it['change']['direction']} ${it['change']['absolute'].abs()})' : (it['change']?['error'] ?? '')}',
                        ),
                        trailing: Chip(
                          label: Text(it['latest']['status']),
                          backgroundColor: statusColor(it['latest']['status'])
                              .withValues(alpha: .15),
                        ),
                        onTap: () => showModalBottomSheet(
                          context: ctx,
                          builder: (_) => ListView(
                            padding: const EdgeInsets.all(16),
                            children: [
                              Text(
                                it['name'],
                                style: const TextStyle(
                                  fontWeight: FontWeight.bold,
                                  fontSize: 18,
                                ),
                              ),
                              for (final s in it['series'])
                                Text(
                                  '${s['date']}: ${s['value']} ${s['unit'] ?? ''}  (${s['status']})',
                                ),
                              const SizedBox(height: 8),
                              const Text(
                                'Numerical comparison only. Please discuss results with your doctor.',
                                style: TextStyle(fontStyle: FontStyle.italic),
                              ),
                            ],
                          ),
                        ),
                      ),
                    ),
                ],
              ),
      ),
    );
  }
}

// ---------------------------------------------------------------------- ask
class AskScreen extends StatefulWidget {
  const AskScreen({super.key});
  @override
  State<AskScreen> createState() => _AskScreenState();
}

class _AskScreenState extends State<AskScreen> {
  final q = TextEditingController();
  final List<Map<String, dynamic>> log = [];
  bool busy = false;

  Future<void> send() async {
    final text = q.text.trim();
    if (text.length < 2) return;
    setState(() {
      busy = true;
      log.insert(0, {'q': text});
      q.clear();
    });
    try {
      final r = await context.read<Api>().post('/ask', {'question': text});
      setState(() => log[0]['a'] = r);
    } catch (e) {
      setState(
        () => log[0]['a'] = {
          'answer': e.toString(),
          'sources': [],
          'grounded': false,
        },
      );
    } finally {
      setState(() => busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    return Column(
      children: [
        Expanded(
          child: ListView(
            reverse: false,
            padding: const EdgeInsets.all(8),
            children: [
              for (final m in log) ...[
                Align(
                  alignment: Alignment.centerRight,
                  child: Card(
                    color: Colors.red.shade50,
                    child: Padding(
                      padding: const EdgeInsets.all(10),
                      child: Text(m['q']),
                    ),
                  ),
                ),
                if (m['a'] != null)
                  Card(
                    child: Padding(
                      padding: const EdgeInsets.all(10),
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Text(m['a']['answer']),
                          if ((m['a']['sources'] as List).isNotEmpty)
                            const Divider(),
                          for (final s in (m['a']['sources'] as List))
                            Text(
                              'Source: document ${s['document_id']}${s['page'] != null ? ' p${s['page']}' : ''} — ${s['snippet']}',
                              style: const TextStyle(
                                fontSize: 11,
                                color: Colors.black54,
                              ),
                            ),
                        ],
                      ),
                    ),
                  )
                else
                  const LinearProgressIndicator(),
              ],
            ],
          ),
        ),
        Padding(
          padding: const EdgeInsets.all(8),
          child: Row(
            children: [
              Expanded(
                child: TextField(
                  controller: q,
                  onSubmitted: (_) => send(),
                  decoration: InputDecoration(
                    hintText: t(context, 'question'),
                    border: const OutlineInputBorder(),
                  ),
                ),
              ),
              IconButton(
                onPressed: busy ? null : send,
                icon: const Icon(Icons.send),
              ),
            ],
          ),
        ),
      ],
    );
  }
}

// ------------------------------------------------------------------- access
class AccessScreen extends StatelessWidget {
  const AccessScreen({super.key});
  @override
  Widget build(BuildContext context) {
    final api = context.read<Api>();
    return Loader<List<dynamic>>(
      load: () async => [
        await api.get('/access/requests'),
        await api.get('/access/sessions'),
      ],
      builder: (ctx, data, reload) {
        final reqs = data[0] as List, sess = data[1] as List;
        return RefreshIndicator(
          onRefresh: reload,
          child: ListView(
            padding: const EdgeInsets.all(8),
            children: [
              for (final r in reqs)
                Card(
                  child: ListTile(
                    title: Text(
                      '${r['provider']['name']}${r['provider']['verified'] ? ' ✔' : ''}',
                    ),
                    subtitle: Text(
                      '${r['status']} • ${r['requested_at']}${r['message'] != null ? '\n${r['message']}' : ''}',
                    ),
                    isThreeLine: r['message'] != null,
                    trailing: r['status'] == 'pending'
                        ? Row(
                            mainAxisSize: MainAxisSize.min,
                            children: [
                              IconButton(
                                icon: const Icon(
                                  Icons.check_circle,
                                  color: Colors.green,
                                ),
                                onPressed: () async {
                                  final mins = await _askMinutes(ctx);
                                  if (mins == null) return;
                                  await api.post(
                                    '/access/requests/${r['id']}/decision',
                                    {'approve': true, 'minutes': mins},
                                  );
                                  reload();
                                },
                              ),
                              IconButton(
                                icon: const Icon(
                                  Icons.cancel,
                                  color: Colors.red,
                                ),
                                onPressed: () async {
                                  await api.post(
                                    '/access/requests/${r['id']}/decision',
                                    {'approve': false},
                                  );
                                  reload();
                                },
                              ),
                            ],
                          )
                        : null,
                  ),
                ),
              const Divider(),
              for (final s in sess)
                ListTile(
                  leading: Icon(
                    s['state'] == 'active' ? Icons.lock_open : Icons.lock,
                    color: s['state'] == 'active' ? Colors.orange : Colors.grey,
                  ),
                  title: Text(s['provider']),
                  subtitle: Text('${s['state']} • until ${s['expires_at']}'),
                  trailing: s['state'] == 'active'
                      ? TextButton(
                          onPressed: () async {
                            await api.post(
                              '/access/sessions/${s['id']}/revoke',
                            );
                            reload();
                          },
                          child: Text(t(ctx, 'revoke')),
                        )
                      : null,
                ),
            ],
          ),
        );
      },
    );
  }

  Future<int?> _askMinutes(BuildContext c) async {
    int mins = 30;
    return showDialog<int>(
      context: c,
      builder: (_) => StatefulBuilder(
        builder: (ctx, setS) => AlertDialog(
          title: Text(t(c, 'minutes')),
          content: DropdownButton<int>(
            value: mins,
            items: const [15, 30, 60, 120, 240]
                .map((m) => DropdownMenuItem(value: m, child: Text('$m')))
                .toList(),
            onChanged: (v) => setS(() => mins = v!),
          ),
          actions: [
            TextButton(
              onPressed: () => Navigator.pop(ctx),
              child: const Text('Cancel'),
            ),
            FilledButton(
              onPressed: () => Navigator.pop(ctx, mins),
              child: Text(t(c, 'approve')),
            ),
          ],
        ),
      ),
    );
  }
}

// ----------------------------------------------------------------- settings
class SettingsScreen extends StatelessWidget {
  const SettingsScreen({super.key});
  @override
  Widget build(BuildContext context) {
    final api = context.watch<Api>();
    final cur = lang(context);
    return ListView(
      children: [
        ListTile(
          leading: const Icon(Icons.person),
          title: Text(api.user?['full_name'] ?? ''),
          subtitle: Text(api.user?['email'] ?? ''),
        ),
        ListTile(
          leading: const Icon(Icons.badge),
          title: Text(t(context, 'patientId')),
          subtitle: SelectableText(api.user?['patient']?['patient_id'] ?? ''),
        ),
        ListTile(
          leading: const Icon(Icons.language),
          title: Text(t(context, 'language')),
          trailing: SegmentedButton<String>(
            segments: const [
              ButtonSegment(value: 'en', label: Text('EN')),
              ButtonSegment(value: 'ur', label: Text('اردو')),
            ],
            selected: {cur},
            onSelectionChanged: (s) async {
              try {
                final u = await api.patch('/auth/me', {'language': s.first});
                api.updateUser(Map<String, dynamic>.from(u));
              } catch (e) {
                if (context.mounted) snack(context, e.toString());
              }
            },
          ),
        ),
        ListTile(
          leading: const Icon(Icons.summarize),
          title: Text(t(context, 'summary')),
          onTap: () => Navigator.push(
            context,
            MaterialPageRoute(builder: (_) => const SummaryScreen()),
          ),
        ),
        ListTile(
          leading: const Icon(Icons.dns),
          title: Text(t(context, 'server')),
          subtitle: Text(api.baseUrl),
          onTap: () => showServerDialog(context),
        ),
        ListTile(
          leading: const Icon(Icons.logout),
          title: Text(t(context, 'logout')),
          onTap: api.logout,
        ),
      ],
    );
  }
}

class SummaryScreen extends StatelessWidget {
  const SummaryScreen({super.key});
  @override
  Widget build(BuildContext context) {
    final api = context.read<Api>();
    return Scaffold(
      appBar: AppBar(title: Text(t(context, 'summary'))),
      body: Loader<Map<String, dynamic>>(
        load: () async => Map<String, dynamic>.from(await api.get('/summary')),
        builder: (ctx, s, _) => ListView(
          padding: const EdgeInsets.all(16),
          children: [
            Text(
              s['basis'],
              style: const TextStyle(fontStyle: FontStyle.italic),
            ),
            const SizedBox(height: 12),
            const Text(
              'Abnormal latest results',
              style: TextStyle(fontWeight: FontWeight.bold),
            ),
            for (final a in s['abnormal_latest_results'])
              Text(
                '• ${a['test']}: ${a['value']} ${a['unit'] ?? ''} (${a['status']}, ${a['date']})',
              ),
            const SizedBox(height: 12),
            const Text(
              'Medications',
              style: TextStyle(fontWeight: FontWeight.bold),
            ),
            for (final m in s['current_medications'])
              Text(
                '• ${m['name']} ${m['strength'] ?? ''} ${m['frequency'] ?? ''} ${m['duration'] ?? ''}',
              ),
            if (s['follow_up'] != null)
              Text('\nFollow-up: ${s['follow_up']['text']}'),
            Text('\n${s['note']}'),
          ],
        ),
      ),
    );
  }
}

Future<void> showServerDialog(BuildContext context) async {
  final api = context.read<Api>();
  final c = TextEditingController(text: api.baseUrl);
  await showDialog(
    context: context,
    builder: (dialogContext) => AlertDialog(
      title: const Text('Server address'),
      content: TextField(
        controller: c,
        decoration: const InputDecoration(hintText: 'http://192.168.1.10:8000'),
      ),
      actions: [
        TextButton(
          onPressed: () => Navigator.pop(dialogContext),
          child: const Text('Cancel'),
        ),
        FilledButton(
          onPressed: () async {
            await api.setBaseUrl(c.text);
            try {
              await api.loadConfig();
            } catch (_) {}
            if (dialogContext.mounted) Navigator.pop(dialogContext);
          },
          child: const Text('Save'),
        ),
      ],
    ),
  );
}

// ------------------------------------------------------------ notifications
IconData notificationIcon(String type) =>
    {
      'access_requested': Icons.lock_person,
      'access_expiring': Icons.timer,
      'document_ready': Icons.fact_check,
      'document_failed': Icons.error_outline,
      'finding': Icons.rule,
    }[type] ??
    Icons.notifications;

/// Bottom-navigation tab that a notification should open (null = stay on the list).
int? notificationTab(String type) => {
  'access_requested': 5,
  'access_expiring': 5,
  'document_ready': 0,
  'document_failed': 0,
  'finding': 2,
}[type];

String timeAgo(BuildContext c, String iso) {
  final d = DateTime.tryParse(iso);
  if (d == null) return '';
  final diff = DateTime.now().toUtc().difference(d.toUtc());
  if (diff.inMinutes < 1) return t(c, 'justNow');
  if (diff.inMinutes < 60) return '${diff.inMinutes} min';
  if (diff.inHours < 24) return '${diff.inHours} h';
  return '${diff.inDays} d';
}

class NotificationsScreen extends StatefulWidget {
  const NotificationsScreen({super.key});
  @override
  State<NotificationsScreen> createState() => _NotificationsScreenState();
}

class _NotificationsScreenState extends State<NotificationsScreen> {
  List<Map<String, dynamic>> items = [];
  bool loading = true;
  String? error;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    setState(() => loading = true);
    try {
      final d = await context.read<Api>().fetchNotifications();
      items = (d['items'] as List)
          .map((e) => Map<String, dynamic>.from(e as Map))
          .toList();
      error = null;
    } catch (e) {
      error = e.toString();
    }
    if (mounted) setState(() => loading = false);
  }

  Future<void> _open(Map<String, dynamic> n) async {
    final api = context.read<Api>();
    final nav = Navigator.of(context);
    if (n['read'] != true) {
      try {
        await api.markNotificationRead(n['id'] as int);
        n['read'] = true;
      } catch (_) {}
    }
    nav.pop(notificationTab(n['type'] as String));
  }

  @override
  Widget build(BuildContext context) {
    final api = context.read<Api>();
    final lang = (api.user?['language'] as String?) ?? 'en';
    String title(Map n) {
      final k = 'nt_${n['type']}';
      final local = tr(lang, k);
      return local == k ? n['title'] as String : local;
    }

    return Scaffold(
      appBar: AppBar(
        title: Text(t(context, 'notifications')),
        actions: [
          TextButton(
            onPressed: items.any((n) => n['read'] != true)
                ? () async {
                    try {
                      await api.markAllNotificationsRead();
                      setState(() {
                        for (final n in items) {
                          n['read'] = true;
                        }
                      });
                    } catch (e) {
                      if (mounted) snack(context, e.toString());
                    }
                  }
                : null,
            child: Text(t(context, 'markAllRead')),
          ),
        ],
      ),
      body: loading && items.isEmpty
          ? const Center(child: CircularProgressIndicator())
          : error != null && items.isEmpty
          ? Center(
              child: Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  Text(error!),
                  TextButton(onPressed: _load, child: const Text('Retry')),
                ],
              ),
            )
          : RefreshIndicator(
              onRefresh: _load,
              child: items.isEmpty
                  ? ListView(
                      children: [
                        Padding(
                          padding: const EdgeInsets.all(40),
                          child: Center(
                            child: Text(t(context, 'noNotifications')),
                          ),
                        ),
                      ],
                    )
                  : ListView.separated(
                      itemCount: items.length,
                      separatorBuilder: (_, __) => const Divider(height: 1),
                      itemBuilder: (ctx, i) {
                        final n = items[i];
                        final unread = n['read'] != true;
                        return Dismissible(
                          key: ValueKey(n['id']),
                          background: Container(
                            color: Colors.red.shade100,
                            alignment: Alignment.centerRight,
                            padding: const EdgeInsets.only(right: 20),
                            child: const Icon(Icons.delete),
                          ),
                          direction: DismissDirection.endToStart,
                          onDismissed: (_) async {
                            final id = n['id'] as int;
                            setState(() => items.removeAt(i));
                            try {
                              await api.deleteNotification(id);
                              await api.refreshUnread();
                            } catch (e) {
                              if (mounted) {
                                snack(context, e.toString());
                                _load();
                              }
                            }
                          },
                          child: ListTile(
                            tileColor: unread
                                ? Theme.of(ctx).colorScheme.primaryContainer
                                      .withValues(alpha: .35)
                                : null,
                            leading: Icon(
                              notificationIcon(n['type'] as String),
                              color: unread
                                  ? Theme.of(ctx).colorScheme.primary
                                  : Colors.grey,
                            ),
                            title: Text(
                              title(n),
                              style: TextStyle(
                                fontWeight: unread
                                    ? FontWeight.bold
                                    : FontWeight.normal,
                              ),
                            ),
                            subtitle: Text(n['body'] as String),
                            trailing: Text(
                              timeAgo(ctx, n['created_at'] as String),
                              style: const TextStyle(
                                fontSize: 12,
                                color: Colors.black54,
                              ),
                            ),
                            isThreeLine: (n['body'] as String).length > 60,
                            onTap: () => _open(n),
                          ),
                        );
                      },
                    ),
            ),
    );
  }
}

/// Bell with unread badge for the app bar.
class NotificationBell extends StatelessWidget {
  final VoidCallback onPressed;
  const NotificationBell({super.key, required this.onPressed});
  @override
  Widget build(BuildContext context) {
    final unread = context.watch<Api>().unread;
    return IconButton(
      tooltip: t(context, 'notifications'),
      onPressed: onPressed,
      icon: Badge.count(
        count: unread,
        isLabelVisible: unread > 0,
        child: const Icon(Icons.notifications_outlined),
      ),
    );
  }
}
