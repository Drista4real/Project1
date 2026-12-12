import 'package:flutter/material.dart';
import 'package:flutter_bloc/flutter_bloc.dart';
import 'package:project_one/shared/widgets/finance_form.dart';

import '../cubit/envelope_form_cubit.dart';
import '../models/envelope_pillar.dart';
import 'envelope_theme.dart';

Future<bool?> showEnvelopeSheet(BuildContext context, Widget child) =>
    showModalBottomSheet<bool>(
      context: context,
      isScrollControlled: true,
      isDismissible: false,
      enableDrag: false,
      useSafeArea: true,
      backgroundColor: Theme.of(context).colorScheme.surface,
      constraints: const BoxConstraints(maxWidth: 640),
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(24)),
      ),
      builder: (_) {
        final theme = envelopeTheme(Theme.of(context));
        return Theme(
          data: theme,
          child: DefaultTextStyle(
            style: theme.textTheme.bodyMedium!,
            child: child,
          ),
        );
      },
    );

/// Both envelope forms validate, save, and report errors in the same sheet.
class EnvelopeSheetFrame extends StatefulWidget {
  const EnvelopeSheetFrame({
    super.key,
    required this.cubit,
    required this.title,
    required this.saveLabel,
    required this.onSave,
    required this.fields,
    this.errorSpacing = 12,
  });

  final EnvelopeFormCubit cubit;
  final String title, saveLabel;
  final VoidCallback onSave;
  final List<Widget> Function(BuildContext context, bool busy) fields;
  final double errorSpacing;

  @override
  State<EnvelopeSheetFrame> createState() => _EnvelopeSheetFrameState();
}

class _EnvelopeSheetFrameState extends State<EnvelopeSheetFrame> {
  final _form = GlobalKey<FormState>();

  void _save() {
    if (widget.cubit.state.busy || !validateFinanceForm(_form)) return;
    widget.onSave();
  }

  @override
  Widget build(BuildContext context) =>
      BlocConsumer<EnvelopeFormCubit, EnvelopeFormState>(
        bloc: widget.cubit,
        listener: (context, state) {
          if (state.saved) Navigator.pop(context, true);
          if (state.error != null) {
            ScaffoldMessenger.of(
              context,
            ).showSnackBar(SnackBar(content: Text(state.error!)));
          }
        },
        builder: _buildSheet,
      );

  Widget _buildSheet(BuildContext context, EnvelopeFormState state) {
    final busy = state.busy;
    final onClose = busy ? null : () => Navigator.pop(context);
    final keyboard = MediaQuery.viewInsetsOf(context).bottom;
    return PopScope(
      canPop: !busy,
      child: Padding(
        padding: EdgeInsets.only(bottom: keyboard),
        child: SafeArea(
          top: false,
          child: ConstrainedBox(
            constraints: BoxConstraints(
              maxHeight: (MediaQuery.sizeOf(context).height * .92 - keyboard)
                  .clamp(180, double.infinity),
            ),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                const SizedBox(height: 12),
                Container(
                  width: 36,
                  height: 3,
                  decoration: BoxDecoration(
                    color: const Color(0xFFC0C9C1),
                    borderRadius: BorderRadius.circular(4),
                  ),
                ),
                Padding(
                  padding: const EdgeInsets.fromLTRB(20, 8, 8, 4),
                  child: Row(
                    children: [
                      Expanded(
                        child: Text(
                          widget.title,
                          style: TextStyle(
                            fontSize: 17,
                            fontWeight: FontWeight.w600,
                            color: Theme.of(context).colorScheme.primary,
                          ),
                        ),
                      ),
                      IconButton(
                        tooltip: 'Đóng',
                        onPressed: onClose,
                        icon: const Icon(Icons.close, size: 20),
                      ),
                    ],
                  ),
                ),
                Flexible(
                  child: SingleChildScrollView(
                    padding: const EdgeInsets.fromLTRB(20, 0, 20, 8),
                    child: Form(
                      key: _form,
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          ...widget.fields(context, busy),
                          if (state.error != null)
                            Padding(
                              padding: EdgeInsets.only(
                                top: widget.errorSpacing,
                              ),
                              child: Text(
                                state.error!,
                                style: TextStyle(
                                  fontSize: 12,
                                  color: Theme.of(context).colorScheme.error,
                                ),
                              ),
                            ),
                        ],
                      ),
                    ),
                  ),
                ),
                Padding(
                  padding: const EdgeInsets.fromLTRB(20, 12, 20, 16),
                  child: Row(
                    children: [
                      Expanded(
                        child: OutlinedButton(
                          onPressed: onClose,
                          child: const Text('Hủy'),
                        ),
                      ),
                      const SizedBox(width: 12),
                      Expanded(
                        child: FilledButton(
                          onPressed: busy ? null : _save,
                          child: busy
                              ? const SizedBox(
                                  width: 20,
                                  height: 20,
                                  child: CircularProgressIndicator(
                                    strokeWidth: 2,
                                    color: Colors.white,
                                  ),
                                )
                              : Text(widget.saveLabel),
                        ),
                      ),
                    ],
                  ),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}

InputDecoration envelopeInput(BuildContext context, String hint) =>
    InputDecoration(
      hintText: hint,
      filled: true,
      fillColor: Theme.of(context).colorScheme.surfaceContainerHighest,
      hintStyle: TextStyle(
        color: Theme.of(context).colorScheme.onSurfaceVariant,
        fontSize: 13,
      ),
      contentPadding: const EdgeInsets.symmetric(horizontal: 14, vertical: 14),
      border: OutlineInputBorder(
        borderRadius: BorderRadius.circular(8),
        borderSide: BorderSide.none,
      ),
      enabledBorder: OutlineInputBorder(
        borderRadius: BorderRadius.circular(8),
        borderSide: BorderSide.none,
      ),
      focusedBorder: OutlineInputBorder(
        borderRadius: BorderRadius.circular(8),
        borderSide: const BorderSide(color: EnvelopeStyle.primary),
      ),
      errorMaxLines: 2,
    );

class EnvelopeFieldLabel extends StatelessWidget {
  const EnvelopeFieldLabel(this.text, {super.key});
  final String text;
  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.only(top: 12, bottom: 8),
    child: Text(
      text,
      style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w500),
    ),
  );
}
