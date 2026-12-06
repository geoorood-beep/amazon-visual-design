import base64
import contextlib
import io
import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch
import urllib.error
import image25 as m


class ClientTests(unittest.TestCase):
    def run_job(self, command='generate', failure=None, actual=(1024, 1024)):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            prompt = root/'prompt.txt'
            prompt.write_text('Test prompt')
            reference = root/'reference.png'
            # Header fixture only: transport tests, not a generated image.
            png = b'\x89PNG\r\n\x1a\n' + struct.pack('>I', 13) + b'IHDR' + struct.pack('>II', *actual) + b'\x08\x02\x00\x00\x00' + b'0000'
            reference.write_bytes(png)
            args = ['image25', command, '--prompt-file', str(prompt), '--output-dir', str(root/'out')]
            if command == 'edit':
                args += ['--image', str(reference)]
            response = {'data': [{'b64_json': base64.b64encode(png).decode()}]}
            with patch.object(sys, 'argv', args), patch.object(m, 'credential', return_value='secret-test'), patch.object(m, 'request', return_value=(response, 'req-test'), side_effect=failure) as call, contextlib.redirect_stdout(io.StringIO()):
                if failure or actual != (1024, 1024):
                    with self.assertRaises((RuntimeError, ValueError)):
                        m.main()
                else:
                    m.main()
            log = json.loads((root/'out/manifest.json').read_text())
            self.assertNotIn('secret-test', json.dumps(log))
            self.assertEqual(call.call_count, 1)
            self.assertEqual(log['requested_model'], m.MODEL)
            if failure:
                self.assertEqual(log['status'], 'BLOCKED')
                self.assertFalse((root/'out/candidate.png').exists())
            elif actual != (1024, 1024):
                self.assertEqual(log['status'], 'BLOCKED')
                self.assertEqual(log['actual_size'], list(actual))
            else:
                self.assertEqual(log['status'], 'CANDIDATE_SAVED')
                self.assertEqual(log['qa'], 'NOT_REVIEWED')
                self.assertEqual(log['response_model'], 'UNKNOWN')
                self.assertEqual((root/'out/candidate.png').read_bytes(), png)
            route, _, body, content_type = call.call_args.args
            if command == 'generate':
                self.assertEqual(route, '/images/generations')
                self.assertEqual(json.loads(body)['model'], m.MODEL)
            else:
                self.assertEqual(route, '/images/edits')
                self.assertIn(b'name="image[]"', body)
                self.assertIn(png, body)
                self.assertIn(m.MODEL.encode(), body)
                self.assertIn('multipart/form-data', content_type)

    def test_generate(self): self.run_job()
    def test_edit(self): self.run_job('edit')
    def test_failure_no_fallback(self): self.run_job(failure=RuntimeError('test auth failure'))
    def test_wrong_dimensions_blocked(self): self.run_job(actual=(1008, 1024))

    def test_formal_edit_saves_actual_receipt_and_blocks_swapped_input(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            prompt = root / 'prompt.txt'
            prompt.write_text('Fixture prompt', encoding='utf-8')
            reference = root / 'reference.png'
            png = (b'\x89PNG\r\n\x1a\n' + struct.pack('>I', 13) + b'IHDR'
                   + struct.pack('>II', 1024, 1024) + b'\x08\x02\x00\x00\x00' + b'0000')
            reference.write_bytes(png)
            replacement = root / 'replacement.png'
            replacement.write_bytes(png)
            lock_path = root / 'lock.json'
            product = {'sku': 'SAMPLE-01', 'configuration': 'retail', 'baseline_version': 'b1'}
            view = {'view': 'front', 'camera': 'eye_level', 'state': 'assembled'}
            lock = {
                'schema': 'uta-product-lock/v1', 'workflow': 'style', 'rules_version': '3.66',
                **product, 'product_key': 'sample', 'baseline_approved_by': 'approver', 'producer': 'maker',
                'assets': {'geometry': {**product, **view, 'role': 'geometry', 'id': 'g', 'version': 'v1',
                                        'path': str(reference), 'sha256': m.digest(png)}},
                'required_checks': {'shape': {'role': 'geometry', 'required_visible': False}},
                'units': {'S1': {**view, 'route': 'reference', 'references': ['geometry'],
                                 'checks': {'shape': {'required_visible': False, 'assets': ['geometry']}}}},
            }
            lock_path.write_text(json.dumps(lock), encoding='utf-8')
            generated = png[:-4] + b'1111'
            response = {'data': [{'b64_json': base64.b64encode(generated).decode()}]}
            args = ['image25', 'edit', '--product-lock', str(lock_path), '--unit', 'S1',
                    '--prompt-file', str(prompt), '--output-dir', str(root / 'out'), '--image']
            tools = str(Path(m.__file__).resolve().parents[1] / 'tools')
            with patch.object(sys, 'path', [tools, *sys.path]), \
                 patch('style_product.resolve_product_source', return_value=(None, 'verified-absence')), \
                 patch.object(m, 'credential', return_value='secret-test'), contextlib.redirect_stdout(io.StringIO()):
                with patch.object(sys, 'argv', args + [str(replacement)]), patch.object(m, 'request') as call:
                    with self.assertRaisesRegex(ValueError, 'differs from the approved file'):
                        m.main()
                    call.assert_not_called()
                with patch.object(sys, 'argv', args + [str(reference)]), patch.object(m, 'request', return_value=(response, 'req-lock')) as call:
                    m.main()
                    call.assert_called_once()
                raw_response = {'data': [{'b64_json': base64.b64encode(png).decode()}]}
                blocked_args = [str(root / 'blocked') if value == str(root / 'out') else value for value in args]
                with patch.object(sys, 'argv', blocked_args + [str(reference)]), \
                     patch.object(m, 'request', return_value=(raw_response, 'req-copy')):
                    with self.assertRaisesRegex(ValueError, 'product reference cannot be a commercial output'):
                        m.main()
            log = json.loads((root / 'out' / 'manifest.json').read_text(encoding='utf-8'))
            self.assertEqual(log['product_lock_unit'], 'S1')
            self.assertEqual(log['product_lock_submission'], {
                'backend': 'image25', 'id': 'req-lock',
                'inputs': [{'path': str(reference.resolve()), 'sha256': m.digest(png)}],
                'output': {'path': str((root / 'out' / 'candidate.png').resolve()), 'sha256': m.digest(generated)},
            })
            blocked = json.loads((root / 'blocked' / 'manifest.json').read_text(encoding='utf-8'))
            self.assertEqual(blocked['status'], 'BLOCKED')
            self.assertNotIn('product_lock_submission', blocked)

    def test_pinned_371_formal_edit_checks_composition_before_authentication_or_request(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            prompt = root / 'prompt.txt'
            prompt.write_text('Fixture prompt', encoding='utf-8')
            reference = root / 'reference.png'
            reference.write_bytes(b'fixture')
            task = root / 'task.md'
            lock_path = root / 'lock.json'
            output = root / 'out'
            product = {'sku': 'SAMPLE-01', 'configuration': 'retail', 'baseline_version': 'b1'}
            view = {'view': 'front', 'camera': 'eye_level', 'state': 'assembled'}
            tools = str(Path(m.__file__).resolve().parents[1] / 'tools')
            with patch.object(sys, 'path', [tools, *sys.path]), \
                 patch('style_product.resolve_product_source', return_value=(None, 'verified-absence')), \
                 patch.object(m, 'credential') as credential, patch.object(m, 'request') as request:
                version = '3.71'
                lock = {
                    'schema': 'uta-product-lock/v1', 'workflow': 'style', 'rules_version': version,
                    **product, 'product_key': 'sample', 'baseline_approved_by': 'approver', 'producer': 'maker',
                    'assets': {'geometry': {**product, **view, 'role': 'geometry', 'id': 'g', 'version': 'v1',
                                            'path': str(reference), 'sha256': m.digest(reference.read_bytes())}},
                    'required_checks': {'shape': {'role': 'geometry', 'required_visible': False}},
                    'units': {'S1': {**view, 'route': 'reference', 'references': ['geometry'],
                                     'checks': {'shape': {'required_visible': False, 'assets': ['geometry']}}}},
                }
                lock_path.write_text(json.dumps(lock), encoding='utf-8')
                task.write_text(
                    f'UTA-TASK v2\nproduct: sample\nproduct_lock: formal\nrules_version: {version}\ncards: 1\n'
                    '=== cards/sample/S1_scene.md ===\n---\ncard_version: 2\nslot: S1\nproduct: sample\n'
                    'product_view: front\ncamera: eye_level\nproduct_state: assembled\npet: golden retriever\n---\n',
                    encoding='utf-8',
                )
                args = ['image25', 'edit', '--product-lock', str(lock_path), '--unit', 'S1',
                        '--prompt-file', str(prompt), '--output-dir', str(output), '--image', str(reference)]
                with patch.object(sys, 'argv', args), self.assertRaisesRegex(ValueError, '--task'):
                    m.main()
                task_args = args + ['--task', str(task)]
                with patch.object(sys, 'argv', task_args), self.assertRaisesRegex(ValueError, 'scene geometry plan'):
                    m.main()
                with patch.object(sys, 'argv', task_args), \
                     patch('scene_geometry.validate_plan', return_value={'mode': 'controlled_render'}), \
                     patch('composition_preflight.validate_composition'), \
                     self.assertRaisesRegex(ValueError, 'verified controlled render'):
                    m.main()
                task.write_text(task.read_text(encoding='utf-8').replace('pet: golden retriever\n', ''), encoding='utf-8')
                with patch.object(sys, 'argv', task_args), self.assertRaisesRegex(ValueError, 'composition'):
                    m.main()
                lock['units']['S1']['composition'] = {
                    'dimensions_mm': [300, 200, 100], 'dimensions_ref': 'geometry',
                    'support': 'studio table', 'anchors': [], 'frame': [1008, 1024], 'crop': [0, 0, 1008, 1024],
                    'camera': {'projection': 'perspective', 'world_position_mm': [0, -600, 300],
                               'world_forward': [0, 1, 0], 'horizontal_fov_degrees': 50, 'lens_shift': [0, 0]},
                    'parts': {}, 'no_parts_reason': 'single-piece fixture with no separate components',
                }
                lock_path.write_text(json.dumps(lock), encoding='utf-8')
                with patch.object(sys, 'argv', task_args), self.assertRaisesRegex(ValueError, '--size'):
                    m.main()
                credential.assert_not_called()
                request.assert_not_called()
                self.assertFalse(output.exists())

    def test_sizes(self):
        for size in ['2000x2000', '1600x2000', '1952x800', '1280x960']:
            m.validate_size(size)
        for size in ['1464x600', '600x450', '0x0', '99999x99999', 'auto']:
            with self.assertRaises(ValueError): m.validate_size(size)

    def test_spatial_projected_edit_requests_and_records_a_clean_background(self):
        self.run_projected_edit(redraw=False)

    def test_whole_scene_projected_edit_requests_full_image_and_binds_run_to_plan(self):
        self.run_projected_edit(redraw=True)

    def run_projected_edit(self, *, redraw):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            prompt = root / 'prompt.txt'
            original_prompt = 'Arrange an adult and a pet in the kitchen'
            prompt.write_text(original_prompt, encoding='utf-8')
            reference = root / 'guide.png'
            png = (b'\x89PNG\r\n\x1a\n' + struct.pack('>I', 13) + b'IHDR'
                   + struct.pack('>II', 1024, 1024) + b'\x08\x02\x00\x00\x00' + b'0000')
            reference.write_bytes(png)
            raw_response = {'data': [{'b64_json': base64.b64encode(png[:-4] + b'1111').decode()}]}
            plan = {
                'mode': 'projected_codex', 'frame': [1024, 1024], 'camera': 'low_angle', 'view': 'front',
                'targets': {'product': [260, 680, 530, 800]},
                'spatial': {
                    'points': {'right_paw': {'kind': 'pet', 'visible': True},
                               'floor_paw': {'kind': 'ground', 'visible': True},
                               'hidden_paw': {'kind': 'pet', 'visible': False}},
                    'contacts': [['right_paw', 'floor_paw']],
                    'details': {'control_legend': {'visible': True, 'text': 'MAX'}},
                },
                'scene_points': {'right_paw': {'pixel': [575, 790]}, 'floor_paw': {'pixel': [575, 790]}},
            }
            output = root / 'out'
            lock = {'workflow': 'style', 'rules_version': '3.70', '_directory': root,
                    '_style_scene_plans': {'S1': plan},
                    'assets': {'guide': {'sha256': m.digest(png), 'path': str(reference), 'role': 'scene'}},
                    'units': {'S1': {'route': 'reference', 'references': ['guide'],
                                     'composition': {'frame': [1024, 1024], 'support': 'kitchen floor'}}}}
            if redraw:
                plan['finish'] = 'whole_scene_redraw'
                lock['rules_version'] = '3.73'
                lock['units']['S1']['scene_geometry'] = {'plan': {'sha256': 'a' * 64}}
            args = ['image25', 'edit', '--product-lock', str(root / 'lock.json'), '--unit', 'S1',
                    '--task', str(root / 'task.md'), '--prompt-file', str(prompt), '--output-dir', str(output),
                    '--image', str(reference)]
            tools = str(Path(m.__file__).resolve().parents[1] / 'tools')
            with patch.object(sys, 'path', [tools, *sys.path]), patch.object(sys, 'argv', args), \
                 patch('check_set.lock_for_execution', return_value=lock), \
                 patch('product_lock.style_scene_plan', return_value=plan), \
                 patch.object(m, 'credential', return_value='secret-test'), \
                 patch.object(m, 'request', return_value=(raw_response, 'req-clean')) as request, \
                 contextlib.redirect_stdout(io.StringIO()):
                m.main()
            submitted_prompt = (output / 'prompt.txt').read_bytes()
            self.assertIn(original_prompt.encode(), submitted_prompt)
            if redraw:
                self.assertIn(b'complete scene', submitted_prompt)
                self.assertIn(b'approved feature control_legend as shown: MAX', submitted_prompt)
                self.assertNotIn(b'planned product position empty', submitted_prompt)
            else:
                self.assertIn(b'clean background', submitted_prompt)
            self.assertIn(b'camera angle low_angle', submitted_prompt)
            self.assertIn(b'kitchen floor', submitted_prompt)
            self.assertIn(b'[260, 680, 530, 800]', submitted_prompt)
            self.assertIn(b'right_paw at (575.0, 790.0)', submitted_prompt)
            self.assertIn(b'right_paw in physical contact with floor_paw', submitted_prompt)
            self.assertNotIn(b'hidden_paw', submitted_prompt)
            self.assertIn(submitted_prompt, request.call_args.args[2])
            log = json.loads((output / 'manifest.json').read_text(encoding='utf-8'))
            self.assertEqual(log['prompt_sha256'], m.digest(submitted_prompt))
            self.assertEqual(log['status'], 'PENDING_GEOMETRY_REVIEW')
            if redraw:
                self.assertEqual(log['output_role'], 'WHOLE_SCENE_REDRAW')
                self.assertEqual(log['product_lock_submission']['scene_geometry'],
                                 {'finish': 'whole_scene_redraw', 'plan_sha256': 'a' * 64})
            else:
                self.assertEqual(log['output_role'], 'PLACEMENT_BACKGROUND')

    def test_401_does_not_echo_key_or_retry(self):
        error = urllib.error.HTTPError(m.BASE, 401, 'secret-test', {}, io.BytesIO(b'secret-test'))
        with patch.object(m.urllib.request, 'build_opener') as opener:
            opener.return_value.open.side_effect = error
            with self.assertRaises(RuntimeError) as caught:
                m.request('/models/'+m.MODEL, 'secret-test')
            self.assertNotIn('secret-test', str(caught.exception))
            self.assertIn('401', str(caught.exception))
            self.assertEqual(opener.return_value.open.call_count, 1)

    def test_reject_redirect(self):
        self.assertIsNone(m.NoRedirect().redirect_request(None,None,302,'',{},'https://example.com'))


if __name__ == '__main__': unittest.main()
