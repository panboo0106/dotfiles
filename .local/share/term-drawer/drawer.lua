-- Terminal-agnostic readonly Neovim drawer (loaded via `nvim --listen <sock> -R -S drawer.lua`)

local ns = vim.api.nvim_create_namespace("term_drawer_hl")
local sock = vim.env.DRAWER_SOCK or ""

vim.opt.mouse = "a"
vim.opt.number = true
vim.opt.relativenumber = false
vim.opt.wrap = true
vim.opt.linebreak = true
vim.opt.showtabline = 2
vim.opt.laststatus = 3
vim.opt.swapfile = false
vim.opt.cursorline = true
vim.opt.signcolumn = "no"
vim.opt.shortmess:append("IA")

local function tab_label(buf)
  local name = vim.api.nvim_buf_get_name(buf)
  if name == "" then
    return "[No Name]"
  end
  local base = vim.fn.fnamemodify(name, ":t")
  local char_len = vim.fn.strcharlen(base)
  if char_len > 24 then
    base = vim.fn.strcharpart(base, 0, 10) .. "…" .. vim.fn.strcharpart(base, char_len - 11)
  end
  return (base:gsub("%%", "%%%%"))
end

function _G.DrawerTabline()
  local parts = {}
  local cur = vim.api.nvim_get_current_tabpage()
  for idx, tp in ipairs(vim.api.nvim_list_tabpages()) do
    local win = vim.api.nvim_tabpage_get_win(tp)
    local buf = vim.api.nvim_win_get_buf(win)
    local hl = (tp == cur) and "%#TabLineSel#" or "%#TabLine#"
    table.insert(parts, string.format("%s%%%dT %s %%%dX×%%X ", hl, idx, tab_label(buf), idx))
  end
  table.insert(parts, "%#TabLineFill#%T")
  return table.concat(parts)
end

local DRAWER_STATUSLINE = " %t %=%l/%L  j/k scroll · / find · Tab next · q close · Q close all "

local function apply_drawer_chrome()
  vim.opt.showtabline = 2
  vim.opt.laststatus = 3
  vim.opt.tabline = "%!v:lua.DrawerTabline()"
  vim.opt.statusline = DRAWER_STATUSLINE
end

apply_drawer_chrome()

local function clear_highlights(buf)
  if vim.api.nvim_buf_is_valid(buf) then
    vim.api.nvim_buf_clear_namespace(buf, ns, 0, -1)
  end
  vim.cmd("nohlsearch")
end

local function close_current_or_quit()
  if #vim.api.nvim_list_tabpages() > 1 then
    vim.cmd("tabclose!")
  else
    vim.cmd("qa!")
  end
end

local function setup_drawer_buffer(buf)
  if not vim.api.nvim_buf_is_valid(buf) then
    return
  end
  vim.bo[buf].readonly = true
  vim.bo[buf].modifiable = false
  vim.bo[buf].swapfile = false

  local opts = { buffer = buf, silent = true, nowait = true }
  vim.keymap.set("n", "q", close_current_or_quit, opts)
  vim.keymap.set("n", "Q", "<cmd>qa!<cr>", opts)
  vim.keymap.set("n", "<Tab>", "<cmd>tabnext<cr>", opts)
  vim.keymap.set("n", "<S-Tab>", "<cmd>tabprevious<cr>", opts)
  vim.keymap.set("n", "<Esc>", function()
    clear_highlights(buf)
  end, opts)
end

local function jump_and_highlight(buf, start_line, end_line)
  if not vim.api.nvim_buf_is_valid(buf) then
    return
  end
  vim.api.nvim_buf_clear_namespace(buf, ns, 0, -1)
  local line_count = vim.api.nvim_buf_line_count(buf)
  if not start_line or start_line < 1 or line_count < 1 then
    return
  end
  local s = math.min(start_line, line_count)
  local e = (end_line and end_line >= s) and math.min(end_line, line_count) or s
  pcall(vim.api.nvim_win_set_cursor, 0, { s, 0 })
  pcall(vim.cmd, "normal! zz")
  for l = s, e do
    pcall(vim.api.nvim_buf_set_extmark, buf, ns, l - 1, 0, {
      line_hl_group = "Visual",
      priority = 200,
    })
  end
end

local function realpath(p)
  if not p or p == "" then
    return ""
  end
  return vim.uv.fs_realpath(p) or vim.fn.fnamemodify(p, ":p")
end

function _G.DrawerOpen(filepath, start_line, end_line)
  local target = realpath(filepath)
  local found_tp = nil
  for _, tp in ipairs(vim.api.nvim_list_tabpages()) do
    local win = vim.api.nvim_tabpage_get_win(tp)
    local buf = vim.api.nvim_win_get_buf(win)
    if realpath(vim.api.nvim_buf_get_name(buf)) == target then
      found_tp = tp
      break
    end
  end

  if found_tp then
    vim.api.nvim_set_current_tabpage(found_tp)
  else
    vim.cmd("tabnew")
    vim.cmd("silent! view " .. vim.fn.fnameescape(filepath))
  end

  local buf = vim.api.nvim_get_current_buf()
  setup_drawer_buffer(buf)
  jump_and_highlight(buf, tonumber(start_line) or 0, tonumber(end_line) or 0)
  vim.cmd("redrawtabline")
  vim.cmd("redrawstatus")
  return 1
end

function _G.DrawerOpenB64(b64)
  local decoded = vim.base64.decode(b64)
  local payload = vim.json.decode(decoded)
  return _G.DrawerOpen(payload.path, payload.start_line, payload.end_line)
end

local group = vim.api.nvim_create_augroup("TermDrawer", { clear = true })
vim.api.nvim_create_autocmd("User", {
  group = group,
  pattern = "VeryLazy",
  callback = function()
    vim.schedule(apply_drawer_chrome)
  end,
})
vim.api.nvim_create_autocmd("BufEnter", {
  group = group,
  callback = function(ev)
    setup_drawer_buffer(ev.buf)
  end,
})

vim.api.nvim_create_autocmd("VimLeavePre", {
  group = group,
  callback = function()
    if sock ~= "" then
      pcall(os.remove, sock)
    end
  end,
})

local init_buf = vim.api.nvim_get_current_buf()
setup_drawer_buffer(init_buf)
local init_start = tonumber(vim.env.DRAWER_START or "") or 0
local init_end = tonumber(vim.env.DRAWER_END or "") or 0
if init_start > 0 then
  vim.schedule(function()
    jump_and_highlight(vim.api.nvim_get_current_buf(), init_start, init_end)
  end)
end
