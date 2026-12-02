import test from 'node:test';
import assert from 'node:assert/strict';
import {canApprove} from './api.js';
test('approval requires verified state, actual review and typed confirmation',()=>{
 assert.equal(canApprove({status:'verified'},true,'Prakash','APPROVE'),true);
 for(const args of [[{status:'proposed'},true,'Prakash','APPROVE'],[{status:'verified'},false,'Prakash','APPROVE'],[{status:'verified'},true,'','APPROVE'],[{status:'verified'},true,'Prakash','approve']]) assert.equal(canApprove(...args),false);
});
