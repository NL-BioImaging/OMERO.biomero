import React from "react";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import SettingsForm from "./SettingsForm";
import { useAppContext } from "../../AppContext";
import { fetchWorkflowMetadata } from "../../apiService";

// This Jest/jsdom version predates structuredClone; form state is plain data.
beforeAll(() => {
  global.structuredClone = global.structuredClone || ((value) => JSON.parse(JSON.stringify(value)));
});

jest.mock("../../AppContext", () => ({
  useAppContext: jest.fn(),
}));

jest.mock("../../apiService", () => ({
  checkModelVersions: jest.fn(() => Promise.resolve([])),
  clearGitHubCache: jest.fn(),
  slugify: (value) => value,
  fetchWorkflowMetadata: jest.fn(),
}));

jest.mock("@blueprintjs/core", () => {
  const Container = ({ children }) => <div>{children}</div>;
  const Heading = ({ children, ...props }) => <h2 {...props}>{children}</h2>;
  return {
    Card: Container,
    FormGroup: ({ children, helperText, label, labelFor }) => (
      <div>
        {label && <label htmlFor={labelFor}>{label}</label>}
        {children}
        {helperText && <span>{helperText}</span>}
      </div>
    ),
    InputGroup: ({ rightElement: _rightElement, ...props }) => <input {...props} />,
    Button: ({ children, icon: _icon, minimal: _minimal, small: _small, ...props }) => (
      <button {...props}>{children}</button>
    ),
    AnchorButton: ({ children, text, icon: _icon, intent: _intent, outlined: _outlined, minimal: _minimal, small: _small, ...props }) => (
      <a {...props}>{text}{children}</a>
    ),
    Switch: ({ label, ...props }) => (
      <label>
        {label}
        <input type="checkbox" aria-label={label} {...props} />
      </label>
    ),
    H3: Heading,
    H5: Heading,
    H6: Heading,
    Tag: Container,
    Icon: () => null,
    ButtonGroup: Container,
    Tooltip: Container,
    Spinner: () => null,
  };
});

jest.mock("./CollapsibleSection", () => ({ children }) => <section>{children}</section>);
jest.mock("./ConfigSection", () => ({ onAddItem, title, items, onItemChange, onDeleteItem, onResetItem, onRepoBlur }) => (
  <div>
    <button onClick={onAddItem}>Add {title}</button>
    {items.filter(item => item.name).map((item, index) => <div key={index}>
      <input aria-label={`${item.name} Zarr required`} type="checkbox" checked={!!item.isZarrWorkflow}
        onChange={event => onItemChange(index, "isZarrWorkflow", event.target.checked)} />
      <input aria-label={`${item.name} Zarr v3`} type="checkbox" checked={!!item.useZarrV3}
        onChange={event => onItemChange(index, "useZarrV3", event.target.checked)} />
      <input aria-label={`${item.name} originals not required`} type="checkbox" checked={!!item.originalPixelsNotRequired}
        onChange={event => onItemChange(index, "originalPixelsNotRequired", event.target.checked)} />
      <input aria-label={`${item.name} name`} value={item.name}
        onChange={event => onItemChange(index, "name", event.target.value)} />
      <button onClick={() => onResetItem(index)}>Reset {item.name}</button>
      <button onClick={() => onDeleteItem(index)}>Delete {item.name}</button>
      <button onClick={() => onRepoBlur(index)}>Read descriptor {item.name}</button>
    </div>)}
  </div>
));
jest.mock("./ModelCard.js", () => () => null);
jest.mock("./ConverterCard.js", () => () => null);

const config = {
  SSH: { host: "localslurm" },
  SLURM: {
    slurm_data_path: "/data",
    slurm_images_path: "/images",
    slurm_converters_path: "/converters",
    slurm_script_path: "/scripts",
    slurm_data_bind_path: "/data",
    slurm_script_repo: "",
    slurm_image_pull_via_sbatch: "true",
    image_pull_cpus: "1",
    image_pull_mem: "2G",
    image_pull_time: "",
    image_pull_concurrency: "2",
    image_pull_partition: "",
  },
  UI: {},
  ANALYTICS: {
    track_workflows: false,
    enable_job_accounting: false,
    enable_job_progress: false,
    enable_workflow_analytics: false,
  },
  WORKFLOWS: {},
  CONVERTERS: {},
};

function renderShallower(enabled, slurm = {}) {
  useAppContext.mockReturnValue({
    state: { config: { ...config, SLURM: { ...config.SLURM, ...slurm } },
      workflows: [], ui: { shallow_zarr_enabled: enabled } },
    updateState: jest.fn(), loadBiomeroConfig: jest.fn(), saveConfigData: jest.fn(),
  });
  return render(<SettingsForm />);
}

test('missing SSH recovery window shows the recovery default and saves a custom value', async () => {
  renderShallower(false);
  const input = await screen.findByLabelText('SSH recovery window (seconds)');
  expect(input).toHaveValue('900');
  fireEvent.change(input, { target: { value: '1200' } });
  fireEvent.click(screen.getByRole('button', { name: /Save Settings/i }));
  await waitFor(() => expect(useAppContext().saveConfigData).toHaveBeenCalledWith(
    expect.objectContaining({ SLURM: expect.objectContaining({ ssh_recovery_timeout: '1200' }) }),
    expect.any(Array)));
  expect(screen.getByText('BIOMERO_SSH_RECOVERY_TIMEOUT')).toBeInTheDocument();
});

test('the lock command can be set and names its environment override', async () => {
  renderShallower(false);
  const input = await screen.findByLabelText('Slurm Lock Command');
  expect(input).toHaveValue('');
  fireEvent.change(input, { target: { value: 'lockf {busy_exit_code} {lock_file}' } });
  fireEvent.click(screen.getByRole('button', { name: /Save Settings/i }));
  await waitFor(() => expect(useAppContext().saveConfigData).toHaveBeenCalledWith(
    expect.objectContaining({ SLURM: expect.objectContaining({
      slurm_lock_cmd: 'lockf {busy_exit_code} {lock_file}' }) }),
    expect.any(Array)));
  expect(screen.getByText('BIOMERO_SLURM_LOCK_CMD')).toBeInTheDocument();
});

test('saving an unchanged missing recovery window does not opt out', async () => {
  renderShallower(false);
  expect(await screen.findByLabelText('SSH recovery window (seconds)')).toHaveValue('900');
  fireEvent.click(screen.getByRole('button', { name: /Save Settings/i }));
  await waitFor(() => expect(useAppContext().saveConfigData).toHaveBeenCalled());
  expect(useAppContext().saveConfigData.mock.calls[0][0].SLURM)
    .not.toHaveProperty('ssh_recovery_timeout');
});

test.each(['', '0', '1200'])('preserves saved SSH recovery value %s', async value => {
  renderShallower(false, { ssh_recovery_timeout: value });
  expect(await screen.findByLabelText('SSH recovery window (seconds)')).toHaveValue(value);
  fireEvent.click(screen.getByRole('button', { name: /Save Settings/i }));
  await waitFor(() => expect(useAppContext().saveConfigData).toHaveBeenCalledWith(
    expect.objectContaining({ SLURM: expect.objectContaining({ ssh_recovery_timeout: value }) }),
    expect.any(Array)));
});

test('clearing an explicit recovery opt-out saves an inherited default', async () => {
  renderShallower(false, { ssh_recovery_timeout: '0' });
  fireEvent.change(await screen.findByLabelText('SSH recovery window (seconds)'), { target: { value: '' } });
  expect(screen.getByRole('button', { name: /Save Settings/i })).toBeEnabled();
  fireEvent.click(screen.getByRole('button', { name: /Save Settings/i }));
  await waitFor(() => expect(useAppContext().saveConfigData).toHaveBeenCalledWith(
    expect.objectContaining({ SLURM: expect.objectContaining({ ssh_recovery_timeout: '' }) }),
    expect.any(Array)));
});

test.each(['-1', '1.5', 'nan'])('invalid SSH recovery window %s prevents saving', async value => {
  renderShallower(false);
  fireEvent.change(await screen.findByLabelText('SSH recovery window (seconds)'), { target: { value } });
  expect(screen.getByRole('button', { name: /Save Settings/i })).toBeDisabled();
  expect(screen.getByText(/Recovery window must be a whole number/)).toBeInTheDocument();
});

test('the descriptor lookup timeout is saved as typed', async () => {
  renderShallower(false);
  fireEvent.change(await screen.findByLabelText('Descriptor lookup timeout (seconds)'), { target: { value: '8' } });
  fireEvent.click(screen.getByRole('button', { name: /Save Settings/i }));
  await waitFor(() => expect(useAppContext().saveConfigData).toHaveBeenCalledWith(
    expect.objectContaining({ UI: expect.objectContaining({ descriptor_lookup_timeout: '8' }) }),
    expect.any(Array)));
});

test.each(['0', '61', 'slow'])('invalid descriptor lookup timeout %s prevents saving', async value => {
  renderShallower(false);
  fireEvent.change(await screen.findByLabelText('Descriptor lookup timeout (seconds)'), { target: { value } });
  expect(screen.getByRole('button', { name: /Save Settings/i })).toBeDisabled();
  expect(screen.getByText(/whole number of seconds from 1 to 60/)).toBeInTheDocument();
});

test('hides shallower settings when shallow Zarr is disabled', async () => {
  renderShallower(false);
  await screen.findByLabelText('Pull Images via sbatch');
  expect(screen.queryByLabelText('Remote shallowing')).not.toBeInTheDocument();
  expect(screen.queryByLabelText('Shallower workers')).not.toBeInTheDocument();
});

test.each([
  ['display names', 'Slurm Init (Admin Only)', 'Slurm Check Setup (Admin Only)'],
  ['file names', 'SLURM_Init_environment.py', 'SLURM_check_setup.py'],
])('opens installed admin scripts using %s without saving settings', async (_, initName, checkName) => {
  const view = renderShallower(false);
  const context = useAppContext();
  context.state.scripts = [{ name: 'biomero', ul: [{ name: 'admin', ul: [
    { id: 123, name: initName },
    { id: 456, name: checkName },
  ] }] }];
  context.openScriptWindow = jest.fn();
  context.markSlurmInitExecuted = jest.fn();
  context.markSlurmCheckExecuted = jest.fn();
  view.rerender(<SettingsForm />);
  const init = await screen.findByRole('link', { name: 'Open Slurm Init script' });
  expect(init).toHaveAttribute('href', '/webclient/script_ui/123');
  fireEvent.click(init);
  expect(context.openScriptWindow).toHaveBeenLastCalledWith('/webclient/script_ui/123');
  expect(context.markSlurmInitExecuted).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByRole('link', { name: 'Open Slurm Check Setup script' }));
  expect(context.openScriptWindow).toHaveBeenLastCalledWith('/webclient/script_ui/456');
  expect(context.markSlurmCheckExecuted).toHaveBeenCalledTimes(1);
  expect(context.openScriptWindow).toHaveBeenCalledTimes(2);
  expect(context.saveConfigData).not.toHaveBeenCalled();
});

test('does not link to an unavailable admin script', async () => {
  renderShallower(false);
  await screen.findByLabelText('Pull Images via sbatch');
  expect(screen.queryByRole('link', { name: 'Open Slurm Init script' })).not.toBeInTheDocument();
  expect(screen.getByText('Slurm Check Setup')).toHaveAttribute('aria-disabled', 'true');
});

test.each([
  ['missing', {}],
  ['empty', { remote_shallow_zarr: '' }],
  ['false', { remote_shallow_zarr: 'false' }],
])('remote shallowing is off when the setting is %s', async (_, slurm) => {
  renderShallower(true, slurm);
  expect(await screen.findByLabelText('Remote shallowing')).not.toBeChecked();
  expect(screen.queryByLabelText('Shallower workers')).not.toBeInTheDocument();
});

test.each(['true', 'TRUE', '1', 'yes', 'on'])('saved value %s turns remote shallowing on', async (value) => {
  renderShallower(true, { remote_shallow_zarr: value });
  expect(await screen.findByLabelText('Remote shallowing')).toBeChecked();
});

test('the form reads the ini spellings of core: y is not one of them', async () => {
  renderShallower(true, { remote_shallow_zarr: 'y' });
  expect(await screen.findByLabelText('Remote shallowing')).not.toBeChecked();
});

test('says the toggle shows slurm-config.ini and depends on BIOMERO_SHALLOW_ZARR', async () => {
  renderShallower(true);
  await screen.findByLabelText('Remote shallowing');
  expect(screen.getByText(/BIOMERO_SHALLOW_ZARR/)).toBeInTheDocument();
  expect(screen.getByText(/not shown here/)).toBeInTheDocument();
});

test('retains helper settings across switching remote shallowing off and on', async () => {
  renderShallower(true, { remote_shallow_zarr: 'true', remote_shallower_workers: '4' });
  const toggle = await screen.findByLabelText('Remote shallowing');
  expect(toggle).toBeChecked();
  expect(screen.getByLabelText('Shallower workers')).toHaveValue('4');
  fireEvent.click(toggle);
  expect(screen.queryByLabelText('Shallower workers')).not.toBeInTheDocument();
  fireEvent.click(toggle);
  expect(screen.getByLabelText('Shallower workers')).toHaveValue('4');
});

test('the helper image and tool version are not settings', async () => {
  // An INI written by an earlier prerelease may still contain the old keys.
  renderShallower(true, {
    remote_shallow_zarr: 'true', remote_shallower_image: 'registry/helper:old',
    remote_shallower_version: '0.1.0b8',
  });
  await screen.findByLabelText('Shallower workers');
  expect(screen.queryByLabelText('Shallower image')).not.toBeInTheDocument();
  expect(screen.queryByLabelText('Shallower tool version')).not.toBeInTheDocument();
});

test('honours saved remote opt-out', async () => {
  renderShallower(true, { remote_shallow_zarr: 'false' });
  expect(await screen.findByLabelText('Remote shallowing')).not.toBeChecked();
  expect(screen.queryByLabelText('Shallower workers')).not.toBeInTheDocument();
});

test('enabling remote shallowing from the default saves true', async () => {
  renderShallower(true);
  fireEvent.click(await screen.findByLabelText('Remote shallowing'));
  fireEvent.click(screen.getByRole('button', { name: 'Save Settings' }));
  await waitFor(() => expect(useAppContext().saveConfigData).toHaveBeenCalledWith(
    expect.objectContaining({ SLURM: expect.objectContaining({ remote_shallow_zarr: 'true' }) }),
    expect.anything()));
});

test('saves opt-out without deleting hidden helper values', async () => {
  renderShallower(true, { remote_shallow_zarr: 'true', remote_shallower_workers: '4' });
  fireEvent.click(await screen.findByLabelText('Remote shallowing'));
  fireEvent.click(screen.getByRole('button', { name: 'Save Settings' }));
  await waitFor(() => expect(useAppContext().saveConfigData).toHaveBeenCalledWith(
    expect.objectContaining({ SLURM: expect.objectContaining({
      remote_shallow_zarr: 'false', remote_shallower_workers: '4',
    }) }), expect.anything()));
});

test('rejects non-positive workers only while remote shallowing is enabled', async () => {
  renderShallower(true, { remote_shallow_zarr: 'true', remote_shallower_workers: '0' });
  const toggle = await screen.findByLabelText('Remote shallowing');
  expect(screen.getByRole('alert')).toHaveTextContent('positive integer');
  expect(screen.getByRole('button', { name: 'Save Settings' })).toBeDisabled();
  fireEvent.click(toggle);
  expect(screen.getByRole('button', { name: 'Save Settings' })).not.toBeDisabled();
});

test("shows all scheduler-native image-pull controls and portable partition guidance", async () => {
  useAppContext.mockReturnValue({
    state: { config, workflows: [] },
    updateState: jest.fn(),
    loadBiomeroConfig: jest.fn(),
    saveConfigData: jest.fn(),
  });

  render(<SettingsForm />);

  expect(await screen.findByLabelText("Pull Images via sbatch")).toBeChecked();
  expect(screen.getByText("Pull CPUs")).toBeInTheDocument();
  expect(screen.getByText("Pull Memory")).toBeInTheDocument();
  expect(screen.getByText("Pull Time")).toBeInTheDocument();
  expect(screen.getByText("Pull Concurrency")).toBeInTheDocument();
  expect(screen.getByText("Pull Partition")).toBeInTheDocument();
  expect(screen.getByText("sbatch_cpus-per-task")).toBeInTheDocument();
  expect(screen.getByText("sbatch_mem")).toBeInTheDocument();
  expect(screen.getAllByText(/Leave blank to inherit/)).not.toHaveLength(0);
  expect(screen.getByText("BIOMERO_PULL_PARTITION")).toBeInTheDocument();
});

test("an added empty workflow disables saving", async () => {
  renderShallower(false);
  await screen.findByLabelText("Pull Images via sbatch");
  fireEvent.click(screen.getByRole("button", { name: /Add.*Workflow/i }));
  expect(screen.getByRole("button", { name: "Save Settings" })).toBeDisabled();
  expect(useAppContext().saveConfigData).not.toHaveBeenCalled();
});

function renderZarrPolicy(ui = {}, metadata = { "schema-version": "bilayers:0.1.0" }) {
  useAppContext.mockReturnValue({
    state: { config: { ...config, UI: { zarr_workflows: '["seg"]', ...ui }, WORKFLOWS: {
      seg: "seg", seg_repo: "https://github.com/org/seg/tree/v1", seg_job: "jobs/seg.sh",
    } }, workflows: [{ name: "seg", githubUrl: "https://github.com/org/seg/tree/v1", metadata }] },
    updateState: jest.fn(), loadBiomeroConfig: jest.fn(), saveConfigData: jest.fn(),
  });
  render(<SettingsForm />);
}

test.each([undefined, '', '[]'])('defaults original-pixel policy off for %s and persists a manual selection', async (value) => {
  renderZarrPolicy({ original_pixels_not_required_workflows: value });
  const toggle = await screen.findByLabelText('seg originals not required');
  expect(toggle).not.toBeChecked();
  fireEvent.click(toggle);
  fireEvent.click(screen.getByRole('button', { name: 'Save Settings' }));
  await waitFor(() => expect(useAppContext().saveConfigData).toHaveBeenCalledWith(
    expect.objectContaining({ UI: expect.objectContaining({ original_pixels_not_required_workflows: '["seg"]' }) }),
    expect.anything()));
});

test('original-pixel selection survives descriptor refresh and follows rename, reset and deletion', async () => {
  renderZarrPolicy({ original_pixels_not_required_workflows: '["seg"]', custom_setting: 'keep' });
  const toggle = await screen.findByLabelText('seg originals not required');
  expect(toggle).toBeChecked();
  fireEvent.click(toggle);
  fireEvent.click(screen.getByRole('button', { name: 'Reset seg' }));
  expect(toggle).toBeChecked();
  fetchWorkflowMetadata.mockResolvedValue({ 'schema-version': 'bilayers:0.1.0', 'requires-zarr': true });
  fireEvent.click(screen.getByRole('button', { name: 'Read descriptor seg' }));
  await waitFor(() => expect(fetchWorkflowMetadata).toHaveBeenCalled());
  expect(toggle).toBeChecked();
  fireEvent.change(screen.getByLabelText('seg name'), { target: { value: 'renamed' } });
  fireEvent.click(screen.getByRole('button', { name: 'Save Settings' }));
  await waitFor(() => expect(useAppContext().saveConfigData).toHaveBeenLastCalledWith(
    expect.objectContaining({ UI: expect.objectContaining({ original_pixels_not_required_workflows: '["renamed"]', custom_setting: 'keep' }) }),
    expect.anything()));
  fireEvent.click(screen.getByRole('button', { name: 'Delete renamed' }));
  fireEvent.click(screen.getByRole('button', { name: 'Save Settings' }));
  await waitFor(() => expect(useAppContext().saveConfigData).toHaveBeenLastCalledWith(
    expect.objectContaining({ UI: expect.objectContaining({ original_pixels_not_required_workflows: '[]' }) }),
    expect.anything()));
});

test('defaults to v2 and saves an explicit per-workflow v3 opt-in', async () => {
  renderZarrPolicy();
  const toggle = await screen.findByLabelText('seg Zarr v3');
  expect(toggle).not.toBeChecked();
  fireEvent.click(toggle);
  fireEvent.click(screen.getByRole('button', { name: 'Save Settings' }));
  await waitFor(() => expect(useAppContext().saveConfigData).toHaveBeenCalledWith(
    expect.objectContaining({ UI: expect.objectContaining({ zarr_v3_workflows: '["seg"]' }) }),
    expect.anything()));
});

test('turning off Zarr clears its v3 suboption and persists both lists', async () => {
  renderZarrPolicy({ zarr_v3_workflows: '["seg"]' });
  fireEvent.click(await screen.findByLabelText('seg Zarr required'));
  expect(screen.getByLabelText('seg Zarr v3')).not.toBeChecked();
  fireEvent.click(screen.getByRole('button', { name: 'Save Settings' }));
  await waitFor(() => expect(useAppContext().saveConfigData).toHaveBeenLastCalledWith(
    expect.objectContaining({ UI: expect.objectContaining({ zarr_workflows: '[]', zarr_v3_workflows: '[]' }) }),
    expect.anything()));
});

test.each(['requires-zarr', 'requires-plate'])(
  'descriptor-required input permits v3 and preserves the choice through a rename: %s', async (requirement) => {
    renderZarrPolicy({ zarr_workflows: '[]' }, { 'schema-version': 'bilayers:0.1.0', [requirement]: true });
    fireEvent.click(await screen.findByLabelText('seg Zarr v3'));
    fireEvent.change(screen.getByLabelText('seg name'), { target: { value: 'renamed' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save Settings' }));
    await waitFor(() => expect(useAppContext().saveConfigData).toHaveBeenLastCalledWith(
      expect.objectContaining({ UI: expect.objectContaining({ zarr_workflows: '["renamed"]', zarr_v3_workflows: '["renamed"]' }) }), expect.anything()));
  }
);

test('descriptor refresh retains a manual version choice without inferring v3 from Zarr support', async () => {
  renderZarrPolicy({ zarr_v3_workflows: '["seg"]' });
  await screen.findByLabelText('seg Zarr v3');
  fetchWorkflowMetadata.mockResolvedValue({ 'schema-version': 'bilayers:0.1.0', 'requires-zarr': true });
  fireEvent.click(screen.getByRole('button', { name: 'Read descriptor seg' }));
  await waitFor(() => expect(fetchWorkflowMetadata).toHaveBeenCalled());
  expect(screen.getByLabelText('seg Zarr v3')).toBeChecked();
  fireEvent.click(screen.getByLabelText('seg Zarr v3'));
  fireEvent.click(screen.getByRole('button', { name: 'Read descriptor seg' }));
  await waitFor(() => expect(fetchWorkflowMetadata).toHaveBeenCalledTimes(2));
  expect(screen.getByLabelText('seg Zarr v3')).not.toBeChecked();
});

test('rejects an orphaned v3 opt-in until Zarr input is enabled', async () => {
  renderZarrPolicy({ zarr_workflows: '[]', zarr_v3_workflows: '["seg"]' }, { 'schema-version': 'cytomine-0.1' });
  await screen.findByLabelText('seg Zarr v3');
  expect(screen.getByRole('button', { name: 'Save Settings' })).toBeDisabled();
  expect(screen.getByRole('alert')).toHaveTextContent('Zarr Format Required');
  expect(useAppContext().saveConfigData).not.toHaveBeenCalled();
  fireEvent.click(screen.getByLabelText('seg Zarr required'));
  expect(screen.getByRole('button', { name: 'Save Settings' })).toBeEnabled();
  fireEvent.click(screen.getByRole('button', { name: 'Save Settings' }));
  await waitFor(() => expect(useAppContext().saveConfigData).toHaveBeenLastCalledWith(
    expect.objectContaining({ UI: expect.objectContaining({ zarr_workflows: '["seg"]', zarr_v3_workflows: '["seg"]' }) }), expect.anything()));
});

test('an unavailable descriptor preserves the saved choice but blocks an invalid save', async () => {
  renderZarrPolicy({ zarr_workflows: '[]', zarr_v3_workflows: '["seg"]' }, null);
  await screen.findByLabelText('seg Zarr v3');
  expect(screen.getByLabelText('seg Zarr v3')).toBeChecked();
  expect(screen.getByRole('button', { name: 'Save Settings' })).toBeDisabled();
  fireEvent.click(screen.getByLabelText('seg Zarr required'));
  fireEvent.click(screen.getByRole('button', { name: 'Save Settings' }));
  await waitFor(() => expect(useAppContext().saveConfigData).toHaveBeenLastCalledWith(
    expect.objectContaining({ UI: expect.objectContaining({ zarr_v3_workflows: '["seg"]' }) }), expect.anything()));
});

test('loads, resets, renames and deletes the v3 workflow selection', async () => {
  renderZarrPolicy({ zarr_v3_workflows: '["seg"]', custom_setting: 'keep' });
  const toggle = await screen.findByLabelText('seg Zarr v3');
  expect(toggle).toBeChecked();
  fireEvent.click(toggle);
  fireEvent.click(screen.getByRole('button', { name: 'Reset seg' }));
  expect(toggle).toBeChecked();
  fireEvent.change(screen.getByLabelText('seg name'), { target: { value: 'renamed' } });
  fireEvent.click(screen.getByRole('button', { name: 'Save Settings' }));
  await waitFor(() => expect(useAppContext().saveConfigData).toHaveBeenLastCalledWith(
    expect.objectContaining({ UI: expect.objectContaining({
      zarr_v3_workflows: '["renamed"]', custom_setting: 'keep',
    }) }), expect.anything()));
  fireEvent.click(screen.getByRole('button', { name: 'Delete renamed' }));
  fireEvent.click(screen.getByRole('button', { name: 'Save Settings' }));
  await waitFor(() => expect(useAppContext().saveConfigData).toHaveBeenLastCalledWith(
    expect.objectContaining({ UI: expect.objectContaining({ zarr_v3_workflows: '[]' }) }),
    expect.anything()));
});

test('cluster check settings show their defaults, save custom values and name their overrides', async () => {
  renderShallower(false);
  const timeout = await screen.findByLabelText('Cluster check timeout (seconds)');
  const interval = screen.getByLabelText('Cluster check interval (seconds)');
  expect(timeout).toHaveValue('10');
  expect(interval).toHaveValue('60');
  fireEvent.change(timeout, { target: { value: '20' } });
  fireEvent.change(interval, { target: { value: '120' } });
  fireEvent.click(screen.getByRole('button', { name: /Save Settings/i }));
  await waitFor(() => expect(useAppContext().saveConfigData).toHaveBeenCalledWith(
    expect.objectContaining({ SLURM: expect.objectContaining({
      cluster_check_timeout: '20', cluster_check_interval: '120' }) }),
    expect.any(Array)));
  expect(screen.getByText('BIOMERO_CLUSTER_CHECK_TIMEOUT')).toBeInTheDocument();
  expect(screen.getByText('BIOMERO_CLUSTER_CHECK_INTERVAL')).toBeInTheDocument();
});

test('unchanged cluster check defaults are not saved', async () => {
  renderShallower(false);
  expect(await screen.findByLabelText('Cluster check timeout (seconds)')).toHaveValue('10');
  fireEvent.click(screen.getByRole('button', { name: /Save Settings/i }));
  await waitFor(() => expect(useAppContext().saveConfigData).toHaveBeenCalled());
  expect(useAppContext().saveConfigData.mock.calls[0][0].SLURM).not.toHaveProperty('cluster_check_timeout');
  expect(useAppContext().saveConfigData.mock.calls[0][0].SLURM).not.toHaveProperty('cluster_check_interval');
});

test.each([
  ['Cluster check timeout (seconds)', '0'], ['Cluster check timeout (seconds)', '301'],
  ['Cluster check timeout (seconds)', 'abc'], ['Cluster check interval (seconds)', '4'],
  ['Cluster check interval (seconds)', '3601'], ['Cluster check interval (seconds)', '1.5'],
])('invalid %s value %s prevents saving', async (label, value) => {
  renderShallower(false);
  fireEvent.change(await screen.findByLabelText(label), { target: { value } });
  expect(screen.getByRole('button', { name: /Save Settings/i })).toBeDisabled();
  expect(screen.getAllByRole('alert').length).toBeGreaterThan(0);
});
