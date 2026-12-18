import React from 'react';
import { render, screen, waitFor, act } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import WorkflowForm from './WorkflowForm';
import { useAppContext } from '../../AppContext';
import { fetchWorkflowMetadataCached } from '../../apiService';

jest.mock('../../AppContext', () => ({ useAppContext: jest.fn() }));
jest.mock('../../apiService', () => ({ fetchWorkflowMetadataCached: jest.fn() }));
jest.mock('./HistoryFeedback', () => ({
  HistoryFieldCue: () => null, WorkflowStepIntro: () => null,
}));

test.each([
  [{ zarr_workflows: '["seg"]' }, {}, '0.4', true],
  [{ zarr_workflows: '["seg"]', zarr_v3_workflows: '["seg"]' }, {}, '0.5', true],
  [{ plate_workflows: '["seg"]', zarr_v3_workflows: '["seg"]' }, {}, '0.5', true],
  [{ zarr_v3_workflows: '["seg"]' }, { 'requires-zarr': true }, '0.5', true],
  [{ zarr_v3_workflows: '["seg"]' }, {}, '0.4', false],
])('passes the UI format choice through form data: %j', (ui, metadata, expected, zarr) => {
  const updateState = jest.fn();
  useAppContext.mockReturnValue({ updateState, state: {
    selectedWorkflow: { name: 'seg', metadata: { inputs: [], ...metadata } },
    config: { UI: ui }, formData: { omeZarrVersion: '0.5', useZarrFormat: false },
  } });
  render(<WorkflowForm />);
  expect(updateState).toHaveBeenCalledWith({ formData: expect.objectContaining({
    omeZarrVersion: expected, useZarrFormat: zarr,
  }) });
});

describe('version parameter notice', () => {
  const configuredInputs = [{ id: 'old', name: 'Old flag', type: 'string' }, { id: 'keep', name: 'Keep', type: 'string' }];
  const renderForm = (formVersion = 'v0.5.0') => {
    const updateState = jest.fn();
    useAppContext.mockReturnValue({ updateState, state: {
      slurmStatus: 'online', formData: { version: formVersion },
      selectedWorkflow: { name: 'seg', githubUrl: 'https://github.com/o/seg/tree/v0.5.0', metadata: { inputs: configuredInputs } },
      workflowVersions: { seg: { available_versions: ['v0.5.0', 'v0.6.2', 'v0.7.0'], latest_version: 'v0.7.0' } },
    } });
    render(<WorkflowForm />);
    return updateState;
  };
  const selectVersion = (version) => userEvent.selectOptions(screen.getByRole('combobox'), version);

  beforeEach(() => fetchWorkflowMetadataCached.mockReset());

  test('names the removed parameter and leaves the form unchanged', async () => {
    fetchWorkflowMetadataCached.mockResolvedValue({ inputs: [configuredInputs[1], { id: 'new', name: 'Brand new', type: 'string' }] });
    const updateState = renderForm();
    await selectVersion('v0.6.2');
    expect(await screen.findByText(/Removed: Old flag\. New: Brand new\./)).toBeInTheDocument();
    expect(fetchWorkflowMetadataCached).toHaveBeenCalledWith('https://github.com/o/seg/tree/v0.6.2');
    expect(screen.getByText('Old flag')).toBeInTheDocument();
    expect(updateState).not.toHaveBeenCalledWith({ formData: expect.objectContaining({ new: expect.anything() }) });
  });

  test('shows nothing for identical parameters or the configured version', async () => {
    fetchWorkflowMetadataCached.mockResolvedValue({ inputs: configuredInputs });
    renderForm();
    await selectVersion('v0.6.2');
    await waitFor(() => expect(fetchWorkflowMetadataCached).toHaveBeenCalledTimes(1));
    expect(screen.queryByText(/other parameters/)).not.toBeInTheDocument();
    await selectVersion('v0.5.0');
    expect(fetchWorkflowMetadataCached).toHaveBeenCalledTimes(1);
  });

  test('makes no descriptor request while the version is still empty and defaults to the configured one', async () => {
    renderForm('');
    await waitFor(() => expect(screen.getByRole('combobox')).toHaveValue('v0.5.0'));
    expect(fetchWorkflowMetadataCached).not.toHaveBeenCalled();
  });

  test('removes the notice and skips the lookup when going back to the configured version', async () => {
    fetchWorkflowMetadataCached.mockResolvedValue({ inputs: [configuredInputs[1]] });
    renderForm();
    await selectVersion('v0.6.2');
    expect(await screen.findByText(/Removed: Old flag\./)).toBeInTheDocument();
    await selectVersion('v0.5.0');
    expect(screen.queryByText(/Removed: Old flag/)).not.toBeInTheDocument();
    expect(fetchWorkflowMetadataCached).toHaveBeenCalledTimes(1);
  });

  test('treats an answer without inputs as a failed check, not as removed parameters', async () => {
    jest.spyOn(console, 'warn').mockImplementation(() => {});
    fetchWorkflowMetadataCached.mockResolvedValue({});
    renderForm();
    await selectVersion('v0.6.2');
    expect(await screen.findByText(/could not be compared/)).toBeInTheDocument();
    expect(screen.queryByText(/Removed/)).not.toBeInTheDocument();
  });

  test('says so when the other version cannot be checked and keeps the form usable', async () => {
    jest.spyOn(console, 'warn').mockImplementation(() => {});
    fetchWorkflowMetadataCached.mockRejectedValue(new Error('offline'));
    renderForm();
    await selectVersion('v0.6.2');
    expect(await screen.findByText(/could not be compared/)).toBeInTheDocument();
    expect(screen.getByText('Keep')).toBeInTheDocument();
  });

  test('ignores a response for a version that is no longer selected', async () => {
    let answerFirst;
    fetchWorkflowMetadataCached
      .mockReturnValueOnce(new Promise((resolve) => { answerFirst = resolve; }))
      .mockResolvedValueOnce({ inputs: [configuredInputs[0]] });
    renderForm();
    await selectVersion('v0.6.2');
    await selectVersion('v0.7.0');
    expect(await screen.findByText(/v0\.7\.0 has other parameters.*Removed: Keep\./)).toBeInTheDocument();
    await act(async () => answerFirst({ inputs: [] }));
    expect(screen.getByText(/Removed: Keep\./)).toBeInTheDocument();
    expect(screen.queryByText(/Old flag, Keep/)).not.toBeInTheDocument();
  });

  test('warns when a previous run set another version', async () => {
    fetchWorkflowMetadataCached.mockResolvedValue({ inputs: [] });
    renderForm('v0.6.2');
    expect(await screen.findByText(/Removed: Old flag, Keep\./)).toBeInTheDocument();
  });
});
