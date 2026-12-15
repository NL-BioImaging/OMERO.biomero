import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import WorkflowForm from './WorkflowForm';
import { useAppContext } from '../../AppContext';
import { ADMIN_SCHEDULED_NOTE, CONSEQUENCE_NOTE } from './ComputeResourceChoice';

jest.mock('../../AppContext', () => ({ useAppContext: jest.fn() }));
jest.mock('./HistoryFeedback', () => ({
  HistoryFieldCue: () => null, WorkflowStepIntro: () => null,
}));

const gpuInput = (defaultValue) => ({
  id: 'use_gpu', name: 'GPU acceleration?', type: 'Boolean', 'default-value': defaultValue,
});

const openForm = ({ inputs, computeOptions, formData = {} }) => {
  const updateState = jest.fn();
  useAppContext.mockReturnValue({ updateState, state: {
    selectedWorkflow: { name: 'cellpose', metadata: { inputs }, computeOptions },
    workflowVersions: { cellpose: { available_versions: ['v1'], latest_version: 'v1' } },
    slurmStatus: 'online',
    formData: { version: 'v1', ...formData },
  } });
  render(<WorkflowForm />);
  return updateState;
};

const submittedUseGpu = (updateState) =>
  updateState.mock.calls.map(([update]) => update.formData?.use_gpu).filter(v => v !== undefined).pop();

test.each([
  ['the admin GPU default over a CPU descriptor', false, { gpuDefault: true, gpuPerRun: true }, true],
  ['the admin CPU default over a GPU descriptor', true, { gpuDefault: false, gpuPerRun: true }, false],
  ['the descriptor default when runs cannot switch resources', true, { gpuDefault: false, gpuPerRun: false }, true],
  ['the descriptor default when the policy is unknown', false, undefined, false],
])('starts from %s', (_, descriptorDefault, computeOptions, expected) => {
  const updateState = openForm({ inputs: [gpuInput(descriptorDefault)], computeOptions });

  expect(submittedUseGpu(updateState)).toBe(expected);
  expect(screen.getByRole('radio', { name: expected ? 'GPU (default)' : 'CPU (default)' })).toBeChecked();
});

test('keeps a value the run already has, such as a restored history run', () => {
  const updateState = openForm({
    inputs: [gpuInput(true)], computeOptions: { gpuDefault: true, gpuPerRun: true },
    formData: { use_gpu: false },
  });

  expect(submittedUseGpu(updateState)).toBe(false);
  expect(screen.getByRole('radio', { name: 'CPU' })).toBeChecked();
  expect(screen.getByRole('radio', { name: 'GPU (default)' })).not.toBeChecked();
});

test('records the user choice as the use_gpu input', () => {
  const updateState = openForm({
    inputs: [gpuInput(true)], computeOptions: { gpuDefault: true, gpuPerRun: true },
    formData: { use_gpu: true },
  });
  updateState.mockClear();

  fireEvent.click(screen.getByRole('radio', { name: 'CPU' }));

  expect(updateState).toHaveBeenCalledWith({ formData: expect.objectContaining({ use_gpu: false }) });
});

test.each([
  [{ gpuDefault: true, gpuPerRun: true }, CONSEQUENCE_NOTE, ADMIN_SCHEDULED_NOTE],
  [undefined, CONSEQUENCE_NOTE, ADMIN_SCHEDULED_NOTE],
  // Without per-run scheduling the choice does not change the queue.
  [{ gpuDefault: true, gpuPerRun: false }, ADMIN_SCHEDULED_NOTE, CONSEQUENCE_NOTE],
])('explains what the choice changes: %j', (computeOptions, shown, hidden) => {
  openForm({ inputs: [gpuInput(true)], computeOptions });

  expect(screen.getByText('Compute resource')).toBeInTheDocument();
  expect(screen.getByText(shown)).toBeInTheDocument();
  expect(screen.queryByText(hidden)).not.toBeInTheDocument();
});

test.each([
  ['a workflow without a use_gpu input', [{ id: 'diameter', name: 'Diameter', type: 'Number', 'default-value': 0 }]],
  ['a use_gpu input that is not a Boolean', [{ id: 'use_gpu', name: 'GPU id', type: 'String', 'default-value': '0' }]],
])('offers no compute choice for %s', (_, inputs) => {
  openForm({ inputs, computeOptions: { gpuDefault: true, gpuPerRun: true } });

  expect(screen.queryByText('Compute resource')).not.toBeInTheDocument();
  expect(screen.queryByRole('radio', { name: /GPU/ })).not.toBeInTheDocument();
});
